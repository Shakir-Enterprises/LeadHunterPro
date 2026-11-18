import { LayoutDashboard, Building2, Users, Search, History, Settings, ShieldCheck, Send, Phone, Briefcase, Mail, MailCheck } from "lucide-react";

export const WORKSPACE_AREAS = [
  { id: "overview", name: "Overview", description: "Your daily workspace", items: [{ to: "/", label: "Work overview", icon: LayoutDashboard }] },
  { id: "discover", name: "Discover", description: "Build your prospect list", items: [{ to: "/research", label: "Company research", icon: Search }, { to: "/leads", label: "Companies", icon: Building2 }, { to: "/contacts", label: "Contacts", icon: Users }, { to: "/linkedin", label: "LinkedIn", icon: Briefcase }] },
  { id: "calling", name: "Calling", description: "Your next conversation", items: [{ to: "/phones", label: "Phone workspace", icon: Phone }] },
  { id: "outreach", name: "Outreach", description: "Prepare, follow up, reply", items: [{ to: "/campaigns", label: "Campaigns", icon: Send }, { to: "/email", label: "Inbox", icon: Mail }, { to: "/email-history", label: "Email activity", icon: MailCheck }] },
  { id: "manage", name: "Manage", description: "Workspace controls", items: [{ to: "/history", label: "Research history", icon: History }, { to: "/settings", label: "Settings", icon: Settings }, { to: "/admin", label: "Administration", icon: ShieldCheck }] },
];

export function workspaceAreas(emails: boolean, phones: boolean, admin: boolean) {
  return WORKSPACE_AREAS.map(area => ({ ...area, items: area.items.filter(item => item.to === "/phones" ? phones : item.to === "/admin" ? admin : emails) })).filter(area => area.items.length > 0);
}
