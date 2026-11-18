import { useEffect, useRef, useState } from "react";
import { Link, NavLink, useLocation } from "react-router-dom";
import { Menu, X, ArrowUpRight } from "lucide-react";
import { useAuth } from "../contexts/AuthContext";
import { canSeeEmails, canSeePhones } from "../lib/verticals";
import { workspaceAreas } from "../lib/workspaceNavigation";

export default function FieldworkNavigation() {
  const { user } = useAuth();
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const drawer = useRef<HTMLDialogElement>(null);
  const areaTabs = useRef<HTMLElement>(null);
  const activeTab = useRef<HTMLAnchorElement>(null);
  const emails = canSeeEmails(user?.category, user?.is_admin, Boolean(user));
  const phones = canSeePhones(user?.category, user?.is_admin, Boolean(user));
  const areas = workspaceAreas(emails, phones, Boolean(user?.is_admin));
  const active = areas.find(area => area.items.some(item => item.to === "/" ? location.pathname === "/" : location.pathname === item.to || location.pathname.startsWith(`${item.to}/`))) || areas[0];
  useEffect(() => { setOpen(false); }, [location.pathname, location.search]);
  useEffect(() => { if (open && !drawer.current?.open) drawer.current?.showModal(); else if (!open) drawer.current?.close(); }, [open]);
  useEffect(() => {
    const tabs = areaTabs.current;
    if (!tabs) return;
    const keepActiveVisible = () => {
      const selected = activeTab.current;
      if (!selected) return;
      const viewport = tabs.getBoundingClientRect();
      const item = selected.getBoundingClientRect();
      if (item.left < viewport.left) tabs.scrollBy({ left: item.left - viewport.left, behavior: "auto" });
      else if (item.right > viewport.right) tabs.scrollBy({ left: item.right - viewport.right, behavior: "auto" });
    };
    keepActiveVisible();
    const resize = new ResizeObserver(keepActiveVisible);
    resize.observe(tabs);
    return () => resize.disconnect();
  }, [active?.id]);
  return <div className="workspace-navigation">
    <div className="workspace-areas"><nav ref={areaTabs} className="area-tabs" aria-label="Workspace areas">{areas.map(area => <Link key={area.id} ref={active?.id === area.id ? activeTab : undefined} to={area.items[0].to} className={`area-tab ${active?.id === area.id ? "is-active" : ""}`} aria-current={active?.id === area.id ? "true" : undefined}>{area.name}</Link>)}</nav><button type="button" className="all-navigation" aria-label="All workspace pages" aria-expanded={open} onClick={() => setOpen(true)}><Menu size={17} aria-hidden="true" /><span>All pages</span></button></div>
    <div className="workspace-context"><span className="area-description">{active?.description}</span><nav aria-label="Workspace navigation" className="context-links">{active?.items.map(({ to, label, icon: Icon }) => <NavLink key={to} to={to} end={to === "/"}><Icon size={15} aria-hidden="true" />{label}</NavLink>)}</nav>{emails && active?.id !== "discover" && <NavLink className="context-start" to="/research">New research<ArrowUpRight size={14} aria-hidden="true" /></NavLink>}</div>
    <dialog ref={drawer} className="navigation-drawer" aria-label="All workspace pages" onCancel={() => setOpen(false)} onClick={e => { if (e.target === drawer.current) setOpen(false); }}><div className="navigation-dialog-head"><strong>Explore your workspace</strong><button type="button" className="topbar-icon" aria-label="Close navigation" onClick={() => setOpen(false)}><X size={20} /></button></div>{areas.map(area => <section key={area.id}><h2>{area.name}</h2>{area.items.map(({ to, label, icon: Icon }) => <NavLink key={to} to={to} end={to === "/"} onClick={() => setOpen(false)}><Icon size={17} aria-hidden="true" />{label}<ArrowUpRight size={14} aria-hidden="true" /></NavLink>)}</section>)}</dialog>
  </div>;
}
