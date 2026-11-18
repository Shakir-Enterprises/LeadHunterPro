import { FormEvent, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router-dom";
import { Search, History, ChevronRight, Moon, Sun, ChevronDown } from "lucide-react";
import { api } from "../api/client";
import { useAuth } from "../contexts/AuthContext";
import { canSeeEmails } from "../lib/verticals";

const TITLES: Record<string, string> = { "/": "Overview", "/research": "Research", "/phones": "Phone workspace", "/leads": "Companies", "/contacts": "Contacts", "/campaigns": "Campaigns", "/email-history": "Email activity", "/email": "Inbox", "/history": "Research history", "/settings": "Settings", "/admin": "Administration", "/linkedin": "LinkedIn" };

export function ConnectionStatus() {
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.health(), refetchInterval: 30_000, staleTime: 25_000, retry: 1 });
  const label = health.isPending ? "Checking" : health.isSuccess ? "Connected" : "Offline";
  return <div className="connection-status" role="status" title={label === "Offline" ? "Server unavailable. Retrying automatically." : "Workspace connection"}><i className={`connection-dot ${health.isPending ? "pending" : health.isSuccess ? "" : "offline"}`} aria-hidden="true" /><span>{label}</span></div>;
}

export default function WorkspaceTopbar() {
  const [q, setQ] = useState("");
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme || "light");
  const search = useRef<HTMLInputElement>(null);
  const navigate = useNavigate();
  const location = useLocation();
  const { user, tenantMode, tenants, activeTenantId, switchTenant } = useAuth();
  const emails = canSeeEmails(user?.category, user?.is_admin, Boolean(user));
  const name = user?.name || user?.username || "Open access";
  const page = TITLES[location.pathname] || (location.pathname.startsWith("/leads/") ? "Company details" : "Workspace");
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (emails && (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); search.current?.focus(); } };
    addEventListener("keydown", onKey); return () => removeEventListener("keydown", onKey);
  }, [emails]);
  function submit(e: FormEvent) { e.preventDefault(); navigate(q.trim() ? `/leads?q=${encodeURIComponent(q.trim())}` : "/leads"); }
  function toggleTheme() { const next = theme === "light" ? "dark" : "light"; document.documentElement.dataset.theme = next; try { localStorage.setItem("leadhunter-theme", next); } catch { /* storage can be disabled */ } setTheme(next); }
  return <header className="workspace-topbar shrink-0">
    <div className="topbar-breadcrumb"><span>Workspace</span><ChevronRight size={12} aria-hidden="true" /><strong>{page}</strong></div>
    {tenantMode && <select aria-label="Active workspace" value={activeTenantId} onChange={e => switchTenant(e.target.value)} className="max-w-48 rounded-lg border border-line bg-surface text-ink text-xs p-2">{tenants.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}</select>}
    {emails && <form className="workspace-search" role="search" onSubmit={submit}><Search size={14} aria-hidden="true" /><input ref={search} value={q} onChange={e => setQ(e.target.value)} aria-label="Search companies and contacts" name="workspace-search" autoComplete="off" placeholder="Search your workspace…" /><kbd aria-hidden="true">⌘ K</kbd></form>}
    <ConnectionStatus />
    <button type="button" className="topbar-icon" onClick={toggleTheme} aria-label={theme === "light" ? "Use dark theme" : "Use light theme"} title={theme === "light" ? "Dark theme" : "Light theme"}>{theme === "light" ? <Moon size={17} aria-hidden="true" /> : <Sun size={17} aria-hidden="true" />}</button>
    {emails && <button type="button" className="topbar-icon topbar-history" onClick={() => navigate("/history")} aria-label="Recent research activity"><History size={17} aria-hidden="true" /></button>}
    <button type="button" className="account-button" onClick={() => navigate(emails ? "/settings" : "/phones")} aria-label={emails ? "Account settings" : "Phone workspace"}><span className="account-avatar">{name.split(/\s+/).map(p => p[0]).slice(0, 2).join("").toUpperCase()}</span><span className="account-details text-left"><strong>{name}</strong><small>{user?.is_admin ? "Administrator" : "Sales team"}</small></span><ChevronDown size={12} className="text-muted hidden xl:block" aria-hidden="true" /></button>
  </header>;
}
