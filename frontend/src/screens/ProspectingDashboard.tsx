import { lazy, Suspense, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { Building2, Users, Target, Gauge, Search, CalendarDays, Phone, Send, ArrowUpRight, ChevronRight, RefreshCw, ChevronDown, Check, CircleDot } from "lucide-react";
import { api } from "../api/client";
import { SectionHeading, EmptyState, RouteLoading } from "../components/WorkspaceUi";
import { STATE_LABEL, timeAgo } from "../lib/format";
import { useAuth } from "../contexts/AuthContext";
import { canSeePhones } from "../lib/verticals";
import type { LeadSummary } from "../types";

const DashboardInsights = lazy(() => import("../components/DashboardInsights"));

export default function ProspectingDashboard() {
  const { user, activeTenantId } = useAuth();
  const phones = canSeePhones(user?.category, user?.is_admin, Boolean(user));
  const [insightsOpen, setInsightsOpen] = useState(false);
  const leadsQ = useQuery({ queryKey: ["dash-leads-first", user?.id, activeTenantId], queryFn: () => api.pageLeads({ folder: "*", limit: 1000, offset: 0 }), staleTime: 30_000 });
  const more = Boolean(leadsQ.data && leadsQ.data.total > leadsQ.data.rows.length);
  const remainingQ = useQuery({
    queryKey: ["dash-leads-rest", user?.id, activeTenantId, leadsQ.dataUpdatedAt],
    enabled: more,
    queryFn: async () => {
      const first = leadsQ.data!;
      const offsets = Array.from({ length: Math.ceil((first.total - first.rows.length) / 1000) }, (_, index) => first.rows.length + index * 1000);
      const rows: LeadSummary[] = [];
      for (let index = 0; index < offsets.length; index += 4) {
        const pages = await Promise.all(offsets.slice(index, index + 4).map(offset => api.pageLeads({ folder: "*", limit: 1000, offset })));
        rows.push(...pages.flatMap(page => page.rows));
      }
      return rows;
    },
    staleTime: 30_000,
  });
  const jobsQ = useQuery({ queryKey: ["dash-jobs", user?.id, activeTenantId], queryFn: () => api.listJobs(), refetchInterval: 60_000 });
  const leads = useMemo(() => [...new Map([...(leadsQ.data?.rows ?? []), ...(remainingQ.data ?? [])].map(lead => [lead.email, lead])).values()], [leadsQ.data, remainingQ.data]);
  const jobs = jobsQ.data ?? [];
  const complete = leadsQ.isSuccess && (!more || remainingQ.isSuccess) && leads.length === (leadsQ.data?.total ?? 0);
  const leadUnavailable = leadsQ.isError && !leadsQ.data;
  const jobsUnavailable = jobsQ.isError && !jobsQ.data;
  const collecting = more && remainingQ.isFetching;
  const changedWhileLoading = more && remainingQ.isSuccess && !complete;
  const refreshing = leadsQ.isFetching || jobsQ.isFetching || collecting;
  const identified = leads.filter(lead => lead.bound).length;
  const recommended = leads.filter(lead => lead.recommendation === "contact_now").length;
  const active = jobs.filter(job => ["running", "queued"].includes(job.state));
  const stats = [
    { label: "Research records", value: (leadsQ.data?.total ?? 0).toLocaleString(), sub: "Your complete saved collection", icon: Building2, to: "/leads?folder=*" },
    { label: "Identified contacts", value: identified.toLocaleString(), sub: complete ? "Linked to research evidence" : "Among loaded records", icon: Users, to: "/leads?folder=*&bound=true" },
    { label: "Recommended now", value: recommended.toLocaleString(), sub: complete ? "Ready for your review" : "Among loaded records", icon: Target, to: "/leads?folder=*&recommendation=contact_now" },
    { label: "Average fit", value: leads.length ? (leads.reduce((sum, lead) => sum + lead.score, 0) / leads.length).toFixed(1) : "—", sub: complete ? "Research score out of 10" : "Among loaded records", icon: Gauge, to: "/leads?folder=*" },
  ];
  const shortlist = useMemo(() => leads.filter(lead => lead.recommendation === "contact_now" && lead.bound).sort((a, b) => b.score - a.score).slice(0, 6), [leads]);
  const recent = useMemo(() => [...jobs].sort((a, b) => b.created_at.localeCompare(a.created_at)).slice(0, 4), [jobs]);
  const date = new Intl.DateTimeFormat(undefined, { weekday: "short", day: "numeric", month: "long" }).format(new Date());
  const updated = leadsQ.dataUpdatedAt ? new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" }).format(leadsQ.dataUpdatedAt) : "";

  return <div className="workspace-page fieldwork-overview">
    <div className="overview-heading">
      <div><div className="overview-date"><CalendarDays size={14} aria-hidden="true" />{date}</div><h1>Work overview</h1><p>Your collection, your research, your next conversation.</p></div>
      <div className="overview-actions"><button type="button" className="secondary-action" onClick={() => { void leadsQ.refetch(); void jobsQ.refetch(); }} disabled={refreshing} aria-label="Refresh workspace" aria-busy={refreshing}><RefreshCw size={16} className={refreshing ? "is-spinning" : ""} aria-hidden="true" /><span>Refresh</span></button><Link to="/research" className="primary-action"><Search size={17} aria-hidden="true" />New research</Link></div>
    </div>
    <section className="overview-metrics" aria-label="Your research collection">
      {stats.map(({ label, value, sub, icon: Icon, to }) => <Link key={label} to={to} className="overview-metric"><span className="metric-label"><Icon size={16} aria-hidden="true" />{label}</span><strong>{leadsQ.isPending || leadUnavailable ? "—" : value}</strong><small>{leadUnavailable ? "Collection unavailable" : sub}</small><ArrowUpRight size={15} className="metric-open" aria-hidden="true" /></Link>)}
    </section>
    <div className="overview-collection-status" role="status"><span>{leadsQ.isPending ? "Loading your collection…" : leadUnavailable ? "Your collection could not be loaded." : collecting ? `Reviewing ${leads.length.toLocaleString()} of ${(leadsQ.data?.total ?? 0).toLocaleString()} research records…` : complete ? `Collection updated${updated ? ` at ${updated}` : ""}.` : "Showing the records loaded so far."}</span>{!leadUnavailable && complete && <span className="overview-verified"><Check size={13} aria-hidden="true" />Saved research data</span>}</div>
    {changedWhileLoading && <div className="workspace-feedback" role="status">The collection changed while loading. Showing {leads.length.toLocaleString()} of {(leadsQ.data?.total ?? 0).toLocaleString()} records.<button type="button" onClick={() => void leadsQ.refetch()} disabled={refreshing}>Refresh collection</button></div>}
    {(leadsQ.isError || remainingQ.isError) && <div role="alert" className="workspace-feedback error">{leadUnavailable ? "Company research is unavailable. Try loading your collection again." : remainingQ.isError ? "Some research records could not be loaded. The shortlist shows available records." : "The refresh failed. Your last loaded collection is still shown."}<button type="button" onClick={() => { void (remainingQ.isError ? remainingQ.refetch() : leadsQ.refetch()); }}>Try again</button></div>}
    <div className="overview-layout">
      <section className="overview-shortlist">
        <SectionHeading title="Your next conversations" subtitle="Highest fit matches with an identified contact."><Link to="/leads?folder=*&recommendation=contact_now" className="overview-section-link">View shortlist<ArrowUpRight size={15} aria-hidden="true" /></Link></SectionHeading>
        {leadsQ.isPending ? <div className="overview-panel-loading" role="status"><span className="route-loading-spinner" aria-hidden="true" />Loading your shortlist…</div> : leadUnavailable ? <EmptyState title="Your shortlist is unavailable"><p>Load your saved research to see recommended contacts.</p><button type="button" className="secondary-action" onClick={() => void leadsQ.refetch()}>Reload collection</button></EmptyState> : shortlist.length === 0 ? <EmptyState title={complete ? "Make room for your next customer" : collecting ? "Looking for your next conversation" : "No matches among loaded records"}><p>{complete ? "Research a focused market, then review the company and contact evidence here." : collecting ? "More records are loading. Qualified matches will appear as the collection is reviewed." : "Available records do not contain a recommended identified contact. Browse your collection or try refreshing."}</p><Link to={complete ? "/research" : "/leads?folder=*"} className="primary-action">{complete ? "Find new companies" : "Browse collection"}</Link></EmptyState> : <div className="overflow-x-auto"><table className="overview-table"><thead><tr><th>Company &amp; source</th><th className="overview-contact-column">Contact</th><th>Fit</th><th><span className="sr-only">Open company</span></th></tr></thead><tbody>{shortlist.map(lead => <tr key={lead.email}><td><Link to={`/leads/${encodeURIComponent(lead.email)}`} state={{ from: "/" }} className="overview-company"><span className="company-monogram">{lead.company.slice(0, 2).toUpperCase()}</span><span><strong>{lead.company}</strong><small>{lead.source.split(" · ").slice(-1)[0] || "Company research"}</small></span></Link></td><td className="overview-contact-column"><strong className="overview-contact">{lead.person || "Company contact"}</strong><small>{lead.role || lead.email}</small></td><td><span className="overview-fit"><span>{lead.score.toFixed(1)}</span><span className="fit-track" aria-hidden="true"><i style={{ width: `${Math.min(100, Math.max(0, lead.score * 10))}%` }} /></span></span></td><td><Link to={`/leads/${encodeURIComponent(lead.email)}`} state={{ from: "/" }} className="topbar-icon" aria-label={`View ${lead.company}`}><ArrowUpRight size={17} aria-hidden="true" /></Link></td></tr>)}</tbody></table></div>}
        <div className="overview-shortlist-footer"><span><Target size={15} aria-hidden="true" />Review the evidence before you reach out.</span><Link to="/leads?folder=*">Browse collection<ChevronRight size={14} aria-hidden="true" /></Link></div>
      </section>
      <aside className="overview-side">
        <section className="overview-research"><SectionHeading title="Recent research"><Link to="/history" className="overview-section-link">History<ArrowUpRight size={14} aria-hidden="true" /></Link></SectionHeading>
          {!jobsUnavailable && jobsQ.isSuccess && <div className="overview-run-summary"><CircleDot size={15} aria-hidden="true" /><span>{active.length ? `${active.length} active ${active.length === 1 ? "search" : "searches"}` : "No active searches"}</span><Link to="/research">Open research</Link></div>}
          {jobsQ.isError && <div className="workspace-feedback error" role="alert">{jobsUnavailable ? "Recent research is unavailable." : "Research refresh failed; showing saved results."}<button type="button" onClick={() => void jobsQ.refetch()}>Try again</button></div>}
          {jobsQ.isPending ? <div className="overview-panel-loading" role="status">Loading recent research…</div> : jobsUnavailable ? null : recent.length === 0 ? <EmptyState title="Choose a focused market"><Link to="/research">Start your first search</Link></EmptyState> : recent.map(job => <Link to="/history" className="overview-run" key={job.id}><span className="overview-run-symbol"><Search size={16} aria-hidden="true" /></span><span><strong>{job.query.search_name || job.query.trade}</strong><small>{job.query.location} · {timeAgo(job.created_at)}</small></span><span className={`overview-run-state state-${job.state}`}>{STATE_LABEL[job.state] || job.state}</span></Link>)}
        </section>
        <section className="overview-workflow"><h2>Keep the work moving</h2>{phones && <Link className="workflow-link" to="/phones"><Phone size={19} aria-hidden="true" /><span><strong>Open your call sheet</strong><small>Numbers, notes and outcomes</small></span><ChevronRight size={15} aria-hidden="true" /></Link>}<Link className="workflow-link" to="/campaigns"><Send size={19} aria-hidden="true" /><span><strong>Prepare your outreach</strong><small>Campaigns and follow-ups</small></span><ChevronRight size={15} aria-hidden="true" /></Link><Link className="workflow-link" to="/contacts"><Users size={19} aria-hidden="true" /><span><strong>Explore your contacts</strong><small>People linked to your research</small></span><ChevronRight size={15} aria-hidden="true" /></Link></section>
      </aside>
    </div>
    {!leadUnavailable && !leadsQ.isPending && <section className="overview-insights"><button type="button" className="overview-insights-toggle" aria-expanded={insightsOpen} aria-controls="overview-insights-content" onClick={() => setInsightsOpen(value => !value)}><span><Gauge size={19} aria-hidden="true" /><strong>Research insights</strong><small>Activity, fit and sources</small></span><ChevronDown size={20} aria-hidden="true" /></button>{insightsOpen && <div id="overview-insights-content"><Suspense fallback={<RouteLoading />}><DashboardInsights leads={leads} /></Suspense></div>}</section>}
  </div>;
}
