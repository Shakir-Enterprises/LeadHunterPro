import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { Search, Moon, Sun, ChevronDown, LogOut, Settings, Building2 } from "lucide-react";
import { api } from "../api/client";
import { useAuth } from "../contexts/AuthContext";
import { canSeeEmails } from "../lib/verticals";
import WorkspaceCommandMenu from "./WorkspaceCommandMenu";

export function ConnectionStatus() {
  const preview = document.documentElement.dataset.preview === "design";
  const health = useQuery({ queryKey: ["health"], queryFn: () => api.health(), enabled: !preview, refetchInterval: 30_000, staleTime: 25_000, retry: 1 });
  const label = preview ? "Preview mode" : health.isPending ? "Connecting" : health.isSuccess ? "Connected" : "Offline";
  return <div className="connection-status" role="status" title={preview ? "Sample data in this browser" : label === "Offline" ? "Server unavailable. Retrying automatically." : "Workspace connection"}><i className={`connection-dot ${preview ? "preview" : health.isPending ? "pending" : health.isSuccess ? "" : "offline"}`} aria-hidden="true" /><span>{label}</span></div>;
}

export default function FieldworkTopbar() {
  const [commandOpen, setCommandOpen] = useState(false);
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme || "light");
  const menu = useRef<HTMLDetailsElement>(null);
  const navigate = useNavigate();
  const { user, logout, tenantMode, tenants, activeTenantId, switchTenant } = useAuth();
  const emails = canSeeEmails(user?.category, user?.is_admin, Boolean(user));
  const name = user?.name || user?.username || "Open access";
  const workspace = tenantMode ? tenants.find(t => t.id === activeTenantId)?.name || "Your workspace" : "Sales workspace";
  useEffect(() => { const onKey = (e: KeyboardEvent) => { const target = e.target as HTMLElement | null; const editing = target?.isContentEditable || Boolean(target?.closest("input,textarea,select")); if (((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") || (e.key === "/" && !editing && !e.altKey && !e.metaKey && !e.ctrlKey)) { e.preventDefault(); if (target?.closest("dialog[open]")) return; if (menu.current) menu.current.open = false; setCommandOpen(true); } if (e.key === "Escape" && menu.current?.open) menu.current.open = false; }; addEventListener("keydown", onKey); return () => removeEventListener("keydown", onKey); }, []);
  useEffect(() => { const outside = (e: MouseEvent) => { if (menu.current?.open && !menu.current.contains(e.target as Node)) menu.current.open = false; }; document.addEventListener("mousedown", outside); return () => document.removeEventListener("mousedown", outside); }, []);
  function toggleTheme() { const next = theme === "light" ? "dark" : "light"; document.documentElement.dataset.theme = next; try { localStorage.setItem("leadhunter-theme", next); } catch { /* storage can be disabled */ } setTheme(next); }
  function accountAction(path: string) { if (menu.current) menu.current.open = false; navigate(path); }
  return <header className="workspace-topbar">
    <Link to={emails ? "/" : "/phones"} className="workspace-brand" aria-label="LeadHunter Pro home"><svg viewBox="0 0 40 40" width="38" height="38" aria-hidden="true"><path d="M6 14V6h8M26 6h8v8M34 26v8h-8M14 34H6v-8" fill="none" stroke="currentColor" strokeWidth="3" /><circle cx="20" cy="20" r="7" fill="none" stroke="currentColor" strokeWidth="2" /><path d="M20 10v6m0 8v6M10 20h6m8 0h6" stroke="currentColor" strokeWidth="2" /></svg><span><strong>LeadHunter<span>Pro</span></strong><small>Find. Connect. Grow.</small></span></Link>
    <div className="workspace-identity"><Building2 size={15} aria-hidden="true" />{tenantMode ? <select aria-label="Active workspace" value={activeTenantId} onChange={e => switchTenant(e.target.value)}>{tenants.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}</select> : <span>{workspace}</span>}</div>
    <button type="button" className="workspace-command-trigger" onClick={() => setCommandOpen(true)} aria-label={emails ? "Search companies and workspace pages" : "Search workspace pages"} aria-haspopup="dialog"><Search size={17} aria-hidden="true" /><span>{emails ? "Search or jump to…" : "Jump to a page…"}</span><kbd aria-hidden="true">Ctrl K</kbd></button>
    <ConnectionStatus /><button type="button" className="topbar-icon" onClick={toggleTheme} aria-label={theme === "light" ? "Use dark theme" : "Use light theme"} title={theme === "light" ? "Dark theme" : "Light theme"}>{theme === "light" ? <Moon size={18} aria-hidden="true" /> : <Sun size={18} aria-hidden="true" />}</button>
    <details className="account-menu" ref={menu}><summary aria-label="Account menu"><span className="account-avatar">{name.split(/\s+/).map(p => p[0]).slice(0, 2).join("").toUpperCase()}</span><span className="account-details"><strong>{name}</strong><small>{user?.is_admin ? "Administrator" : "Your account"}</small></span><ChevronDown size={14} aria-hidden="true" /></summary><div className="account-menu-panel"><span>{name}</span>{emails && <button type="button" onClick={() => accountAction("/settings")}><Settings size={16} aria-hidden="true" />Account settings</button>}{user && <button type="button" onClick={() => { if (menu.current) menu.current.open = false; logout(); }}><LogOut size={16} aria-hidden="true" />Sign out</button>}</div></details>
    {commandOpen && <WorkspaceCommandMenu onClose={() => setCommandOpen(false)} />}
  </header>;
}
