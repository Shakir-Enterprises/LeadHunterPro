import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { ArrowUpRight, Building2, CornerDownLeft, Search, X } from "lucide-react";
import { api } from "../api/client";
import { useAuth } from "../contexts/AuthContext";
import { canSeeEmails, canSeePhones } from "../lib/verticals";
import { workspaceAreas } from "../lib/workspaceNavigation";
import { DialogSurface } from "./DialogSurface";

export default function WorkspaceCommandMenu({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const { user, activeTenantId } = useAuth();
  const emails = canSeeEmails(user?.category, user?.is_admin, Boolean(user));
  const phones = canSeePhones(user?.category, user?.is_admin, Boolean(user));
  const [query, setQuery] = useState("");
  const [debounced, setDebounced] = useState("");
  const [selected, setSelected] = useState(0);
  const options = useRef<Array<HTMLButtonElement | null>>([]);
  const term = query.trim().toLowerCase();
  useEffect(() => { const timer = setTimeout(() => setDebounced(query.trim()), 250); return () => clearTimeout(timer); }, [query]);
  const pages = workspaceAreas(emails, phones, Boolean(user?.is_admin)).flatMap(area => area.items.map(item => ({ ...item, detail: area.name, kind: "page" as const }))).filter(item => `${item.label} ${item.detail}`.toLowerCase().includes(term));
  const companies = useQuery({
    queryKey: ["command-companies", user?.id, activeTenantId, debounced],
    queryFn: () => api.pageLeads({ folder: "*", q: debounced, limit: 5, offset: 0 }),
    enabled: emails && debounced.length >= 2,
    staleTime: 30_000,
  });
  const companyResults = debounced === query.trim() && term.length >= 2 ? (companies.data?.rows ?? []).map(lead => ({ to: `/leads/${encodeURIComponent(lead.email)}`, label: lead.company || lead.email, detail: lead.person || lead.email, icon: Building2, kind: "company" as const })) : [];
  const results = [...pages, ...companyResults];
  const searching = emails && term.length >= 2 && (debounced !== query.trim() || companies.isPending || companies.isFetching);
  const index = Math.min(selected, Math.max(0, results.length - 1));
  useEffect(() => { options.current[index]?.scrollIntoView({ block: "nearest" }); }, [index]);
  function go(to: string) { onClose(); navigate(to); }
  function submit(event: FormEvent) {
    event.preventDefault();
    if (results[index]) go(results[index].to);
    else if (emails && term) go(`/leads?folder=*&q=${encodeURIComponent(query.trim())}`);
  }
  function keyboard(event: KeyboardEvent<HTMLInputElement>) {
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key) || !results.length) return;
    event.preventDefault();
    setSelected(event.key === "Home" ? 0 : event.key === "End" ? results.length - 1 : (index + (event.key === "ArrowDown" ? 1 : -1) + results.length) % results.length);
  }
  return <DialogSurface onClose={onClose} className="command-overlay" labelledBy="command-title">
    <div className="command-panel">
      <h2 className="sr-only" id="command-title">Search companies or open a workspace page</h2>
      <form className="command-search" onSubmit={submit}>
        <Search size={21} aria-hidden="true" />
        <label className="sr-only" htmlFor="command-query">Search companies and workspace pages</label>
        <input id="command-query" value={query} onChange={event => { setQuery(event.target.value); setSelected(0); }} onKeyDown={keyboard} placeholder={emails ? "Search companies or go to a page…" : "Go to a workspace page…"} autoComplete="off" role="combobox" aria-expanded="true" aria-autocomplete="list" aria-controls="command-results" aria-activedescendant={results.length ? `command-option-${index}` : undefined} />
        <button type="button" className="topbar-icon" aria-label="Close search" onClick={onClose}><X size={18} aria-hidden="true" /></button>
      </form>
      <div className="command-results" id="command-results" role="listbox" aria-label="Search results">
        {pages.length > 0 && <p className="command-group" role="presentation">Workspace pages</p>}
        {results.map(({ to, label, detail, icon: Icon, kind }, resultIndex) => <div key={`${kind}-${to}`} role="presentation">
          {kind === "company" && resultIndex === pages.length && <p className="command-group" role="presentation">Company matches</p>}
          <button type="button" ref={element => { options.current[resultIndex] = element; }} role="option" id={`command-option-${resultIndex}`} aria-selected={index === resultIndex} tabIndex={-1} className="command-result" onMouseEnter={() => setSelected(resultIndex)} onClick={() => go(to)}><span className="command-result-icon"><Icon size={18} aria-hidden="true" /></span><span><strong>{label}</strong><small>{detail}</small></span><ArrowUpRight size={16} aria-hidden="true" /></button>
        </div>)}
        {results.length === 0 && <p className="command-empty" role={searching ? "status" : undefined}>{!term ? "No workspace pages are available for this account." : !emails ? "No matching workspace pages." : term.length < 2 ? "Type two or more letters to search your companies." : searching ? "Searching your collection…" : companies.isError ? "No matching pages. Company search is unavailable." : "No matching pages or companies."}</p>}
      </div>
      {searching && results.length > 0 && <p className="command-feedback" role="status">Searching your collection…</p>}
      {emails && companies.isError && debounced === query.trim() && term.length >= 2 && <p className="command-feedback" role="alert">Company search is unavailable. <button type="button" onClick={() => void companies.refetch()}>Try again</button></p>}
      {emails && term && <button type="button" className="command-all" onClick={() => go(`/leads?folder=*&q=${encodeURIComponent(query.trim())}`)}>Search the full collection for “{query.trim()}”<ArrowUpRight size={15} aria-hidden="true" /></button>}
      <footer className="command-footer"><span><kbd>↑</kbd><kbd>↓</kbd> to navigate</span><span><CornerDownLeft size={13} aria-hidden="true" /> to open</span><span><kbd>Esc</kbd> to close</span></footer>
    </div>
  </DialogSurface>;
}
