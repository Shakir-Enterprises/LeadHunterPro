import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowUpRight, Building2, Globe, Link2, Mail, Phone, Search, Trash2, Users } from "lucide-react";
import { api } from "../api/client";
import { CopyButton } from "../components/CopyButton";
import { PageHeader } from "../components/PageHeader";
import { Spinner } from "../components/StatusChip";
import DeleteReasonDialog, { type DeleteReason } from "../components/DeleteReasonDialog";
import "../styles/directory.css";

/**
 * Contacts — the LEAN outreach list. Only identity + contact channels render:
 * name, email, phone (future-ready, empty today), LinkedIn. No scores, no
 * recommendation badges, no reason — that depth belongs on the Companies
 * screen. The user can delete a contact (data management), which removes its
 * dossier + discovery-cache entry so it is never re-researched — after picking
 * a MANDATORY structured reason (the delete dialog) so the AI learns honestly.
 */
export default function Contacts() {
  const qc = useQueryClient();
  const [filter, setFilter] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [contactFilter, setContactFilter] = useState<"" | "linkedin" | "phone">("");
  useEffect(() => {
    const timer = setTimeout(() => setSearchQuery(filter.trim()), 250);
    return () => clearTimeout(timer);
  }, [filter]);
  const pageQ = useInfiniteQuery({
    queryKey: ["leads", { scope: "contacts", q: searchQuery }],
    queryFn: ({ pageParam }) => api.pageLeads({ folder: "*", q: searchQuery || undefined, limit: 250, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (lastPage, pages) => {
      const loaded = pages.reduce((count, page) => count + page.rows.length, 0);
      return lastPage.rows.length && loaded < lastPage.total ? loaded : undefined;
    },
  });
  const { isLoading, isError, error } = pageQ;
  const contacts = pageQ.data?.pages.flatMap(page => page.rows) ?? [];
  const totalContacts = pageQ.data?.pages[0]?.total ?? 0;
  const visible = contacts.filter((c) => {
    if (contactFilter === "linkedin" && !c.linkedin) return false;
    if (contactFilter === "phone" && !c.phone) return false;
    return true;
  });
  const withLinkedIn = contacts.filter((c) => c.linkedin).length;
  const withPhone = contacts.filter((c) => c.phone).length;

  const [busyEmail, setBusyEmail] = useState<string | null>(null);
  // The pending delete: which email the dialog will remove once a reason is
  // chosen. null = dialog closed.
  const [pendingDelete, setPendingDelete] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState("");

  const del = useMutation({
    mutationFn: (v: { email: string; reason: DeleteReason }) =>
      api.deleteLead(v.email, v.reason),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["leads"] }),
  });

  function handleDelete(email: string) {
    setDeleteError("");
    setPendingDelete(email); // open the mandatory-reason dialog
  }

  async function confirmDelete(reason: DeleteReason) {
    if (!pendingDelete) return;
    setBusyEmail(pendingDelete);
    setDeleteError("");
    try {
      await del.mutateAsync({ email: pendingDelete, reason });
      setPendingDelete(null);
    } catch (error) {
      setDeleteError(error instanceof Error ? error.message : "Could not delete this contact. Try again.");
    } finally {
      setBusyEmail(null);
    }
  }

  return (
    <div className="workspace-page contacts-page">
      <div className="directory-heading flex items-center justify-between flex-wrap gap-3">
        <PageHeader
          eyebrow="People & relationships"
          title="Contacts"
          subtitle="The people behind your opportunities. Keep their contact channels within reach."
        />
        <Link to="/leads" className="directory-secondary-action"><Building2 size={16} aria-hidden="true" /> View companies <ArrowUpRight size={15} aria-hidden="true" /></Link>
      </div>

      <div className="contact-workbench">
        <aside className="contact-channel-picker" aria-label="Contact channel filters">
          <h2>Choose a channel</h2>
          <p>Keep the people you can reach in view.</p>
          <button type="button" aria-pressed={!contactFilter} onClick={() => setContactFilter("")}>
            <Users size={19} aria-hidden="true" /><span><strong>All contacts</strong><small>{totalContacts.toLocaleString()} matching your search</small></span>
          </button>
          <button type="button" aria-pressed={contactFilter === "linkedin"} onClick={() => setContactFilter(contactFilter === "linkedin" ? "" : "linkedin")}>
            <Link2 size={19} aria-hidden="true" /><span><strong>LinkedIn available</strong><small>{withLinkedIn.toLocaleString()} in loaded contacts</small></span>
          </button>
          <button type="button" aria-pressed={contactFilter === "phone"} onClick={() => setContactFilter(contactFilter === "phone" ? "" : "phone")}>
            <Phone size={19} aria-hidden="true" /><span><strong>Phone available</strong><small>{withPhone.toLocaleString()} in loaded contacts</small></span>
          </button>
          <div className="contact-channel-note"><Mail size={19} aria-hidden="true" /><p>Open a company to review the research behind a contact. Channel filters apply to the contacts loaded below.</p></div>
        </aside>
        <section className="contact-roster" aria-label="Contact roster">
          <div className="contact-roster-search">
            <label htmlFor="contact-search"><Search size={17} aria-hidden="true" /><span className="sr-only">Search contacts</span>
              <input id="contact-search" aria-label="Search contacts by name, company or email" value={filter} onChange={e => setFilter(e.target.value)} placeholder="Find a person, company or email" />
            </label>
            {filter && <button type="button" onClick={() => setFilter("")} className="directory-secondary-action">Clear search</button>}
            <span role="status">{pageQ.isFetching && !pageQ.isFetchingNextPage ? "Searching…" : `${visible.length.toLocaleString()} shown / ${totalContacts.toLocaleString()} matching`}</span>
          </div>
      {isError && (
        <p role="alert" className="text-[13px] text-rose-300 bg-rose-500/10 rounded-lg px-3 py-2 mt-4">
          Failed to load contacts: {(error as Error).message}
        </p>
      )}

      {isLoading ? (
        <div className="flex items-center gap-2 text-slate-500 text-sm py-16 justify-center">
          <Spinner /> Loading contacts…
        </div>
      ) : isError && contacts.length === 0 ? null : contacts.length === 0 ? (
        <div className="directory-empty">
          <Users size={28} aria-hidden="true" />
          <h2>{searchQuery ? "No contacts match this search" : "Your contact directory starts here"}</h2>
          <p>{searchQuery ? "Try another person, company or email address." : "Research companies to bring their contact details into this workspace."}</p>
          <Link className="directory-secondary-action" to="/research">Start research <ArrowUpRight size={15} aria-hidden="true" /></Link>
        </div>
      ) : visible.length === 0 ? (
        <div className="directory-empty">
          No contacts match{" "}
          {contactFilter === "linkedin" ? "“with LinkedIn”" : contactFilter === "phone" ? "“with phone”" : ""}
          {filter.trim() ? `${contactFilter ? " + " : ""}“${filter.trim()}”` : ""} —{" "}
          <button
            onClick={() => {
              setContactFilter("");
              setFilter("");
            }}
            className="text-indigo-400 hover:underline"
          >
            show all
          </button>
          .
        </div>
      ) : (
        <div className="contact-directory overflow-x-auto" tabIndex={0} role="region" aria-label="Contact directory">
          <div className="directory-list-heading"><div><h2>People &amp; contact channels</h2><p>{visible.length.toLocaleString()} of {contacts.length.toLocaleString()} loaded contacts</p></div><span className="directory-caption">Identity and contact channels</span></div>
          <table className="w-full text-[13.5px]">
            <thead>
              <tr className="bg-white/[0.02] text-left text-[12px] uppercase tracking-wide text-slate-500">
                <th className="px-4 py-3 font-medium">Person</th>
                <th className="px-4 py-3 font-medium">Email</th>
                <th className="px-4 py-3 font-medium">Phone</th>
                <th className="px-4 py-3 font-medium">LinkedIn</th>
                <th className="px-4 py-3 font-medium w-12"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {visible.map((c) => (
                <tr key={c.email} className="border-t border-white/5 hover:bg-white/[0.03]">
                  <td className="px-4 py-3">
                    <div className="company-identity"><span className="company-monogram contact-monogram" aria-hidden="true">{(c.person || c.company || c.email).slice(0, 2).toUpperCase()}</span><div>
                    <Link to={`/leads/${encodeURIComponent(c.email)}`} state={{ from: "/contacts" }} className="contact-name font-medium text-white">{c.person || "Company contact"}</Link>
                    <div className="text-[12px] text-slate-500">{c.company}</div>
                    </div></div>
                  </td>
                  <td className="px-4 py-3">
                    <span className="inline-flex items-center gap-1.5">
                      <a
                        href={`mailto:${c.email}`}
                        className="inline-flex items-center gap-1.5 text-indigo-400 hover:underline break-all"
                      >
                        <Mail className="w-3.5 h-3.5 shrink-0" />
                        {c.email}
                      </a>
                      <CopyButton value={c.email} label="email" />
                    </span>
                  </td>
                  <td className="px-4 py-3 text-slate-300">
                    {c.phone ? (
                      <span className="inline-flex items-center gap-1.5">
                        <Phone className="w-3.5 h-3.5 shrink-0 text-slate-500" />
                        {c.phone}
                        <CopyButton value={c.phone} label="phone" />
                      </span>
                    ) : (
                      <span className="text-slate-600">—</span>
                    )}
                  </td>
                  <td className="px-4 py-3">
                    {c.linkedin ? (
                      <span className="inline-flex items-center gap-1.5">
                        <a
                          href={/^https?:\/\//i.test(c.linkedin) ? c.linkedin : `https://${c.linkedin}`}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1.5 text-indigo-400 hover:underline break-all"
                        >
                          <Globe className="w-3.5 h-3.5 shrink-0" />
                          {c.linkedin}
                        </a>
                        <CopyButton value={c.linkedin} label="LinkedIn URL" />
                      </span>
                    ) : (
                      <span className="text-slate-600">—</span>
                    )}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <button
                      onClick={() => handleDelete(c.email)}
                      disabled={busyEmail === c.email}
                      aria-label={`Delete ${c.email}`}
                      title="Delete (data management)"
                      className="inline-flex items-center justify-center rounded-lg border border-white/5 p-1.5 text-slate-500 hover:text-rose-300 hover:border-rose-400/30 disabled:opacity-50"
                    >
                      {busyEmail === c.email ? (
                        <Spinner className="h-4 w-4" />
                      ) : (
                        <Trash2 className="w-4 h-4" />
                      )}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

          {pageQ.hasNextPage && <div className="directory-load-more"><button type="button" onClick={() => void pageQ.fetchNextPage()} disabled={pageQ.isFetchingNextPage} className="directory-secondary-action">{pageQ.isFetchingNextPage ? <Spinner className="h-4 w-4" /> : null}{pageQ.isFetchingNextPage ? "Loading more contacts…" : `Load more contacts (${contacts.length.toLocaleString()} / ${totalContacts.toLocaleString()})`}</button></div>}
          {isError && <button type="button" onClick={() => void pageQ.refetch()} disabled={pageQ.isFetching} className="directory-secondary-action">Retry contacts</button>}
        </section>
      </div>

      {/* Mandatory structured reason before any delete — the AI learning gate. */}
      <DeleteReasonDialog
        count={pendingDelete ? 1 : 0}
        busy={del.isPending}
        onClose={() => setPendingDelete(null)}
        onConfirm={confirmDelete}
        error={deleteError}
      />
    </div>
  );
}
