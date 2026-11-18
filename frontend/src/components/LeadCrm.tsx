import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, Check, Clock3, Save } from "lucide-react";
import { api } from "../api/client";
import { CRM_STAGES } from "../types";
import type { CrmInput } from "../types";
import { crmStageBadge, crmStageLabel, formatTime, parseUtc } from "../lib/format";
import { Spinner } from "./StatusChip";
import "../styles/directory.css";

/** Keep drafts separate from fetched state so background refreshes cannot erase edits. */
export function LeadCrm({ email }: { email: string }) {
  const qc = useQueryClient();
  const [stageDraft, setStageDraft] = useState<string | null>(null);
  const [actionDraft, setActionDraft] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [saved, setSaved] = useState(false);
  const queryKey = ["lead-crm", email];
  const crm = useQuery({ queryKey, queryFn: () => api.getCrm(email) });
  const save = useMutation({
    mutationFn: (input: CrmInput) => api.updateCrm(email, input),
    onSuccess: (state) => {
      qc.setQueryData(queryKey, state);
      setStageDraft(null);
      setActionDraft(null);
      setNote("");
      setSaved(true);
      // Refresh both the directory's stage filter and the research detail cache.
      void qc.invalidateQueries({ queryKey: ["leads"] });
      void qc.invalidateQueries({ queryKey: ["lead", email] });
      void qc.invalidateQueries({ queryKey: ["admin-activity"] });
      window.dispatchEvent(new CustomEvent("leadhunter:crm-saved", { detail: { email } }));
    },
  });
  const stage = stageDraft ?? crm.data?.crm_status ?? "researched";
  const nextAction = actionDraft ?? crm.data?.next_action ?? "";
  const changed = Boolean(crm.data && (
    stage !== crm.data.crm_status || nextAction.trim() !== crm.data.next_action || note.trim()
  ));
  const editing = () => { setSaved(false); save.reset(); };
  const fieldClass = "mt-2 w-full min-h-11 rounded-lg border border-white/15 bg-black/10 px-3 py-2 text-sm text-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-400 disabled:opacity-60";

  return (
    <section aria-labelledby="lead-crm-title" className="lead-crm dossier-section ui-panel mt-6 rounded-xl border border-white/10 bg-white/[0.02] p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 id="lead-crm-title" className="flex items-center gap-2 text-base font-semibold text-white">
            <Activity aria-hidden="true" className="h-4 w-4 text-indigo-300" /> Relationship workspace
          </h2>
          <p className="mt-1 text-sm text-slate-400">Track this relationship and plan your next conversation.</p>
        </div>
        {crm.data && <span className={`rounded-full px-3 py-1 text-xs font-medium ${crmStageBadge(crm.data.crm_status)}`}>{crmStageLabel(crm.data.crm_status)}</span>}
      </div>

      {crm.isLoading && <p role="status" className="mt-4 flex items-center gap-2 text-sm text-slate-400"><Spinner /> Loading CRM…</p>}
      {crm.isError && <div role="alert" className="mt-4 text-sm text-rose-300">
        <p>Could not load CRM: {crm.error.message}</p>
        <button type="button" onClick={() => void crm.refetch()} disabled={crm.isFetching} className="mt-2 min-h-11 rounded-lg border border-white/15 px-4 text-slate-100 disabled:opacity-50">{crm.isFetching ? "Retrying…" : "Retry"}</button>
      </div>}

      {crm.data && <>
        <div className="crm-workspace-grid">
        <form className="crm-form mt-5" onSubmit={(event) => {
          event.preventDefault();
          if (!changed || save.isPending) return;
          const input: CrmInput = {};
          // Send only edited fields; adding a note must not undo a campaign's stage update.
          if (stage !== crm.data.crm_status) input.status = stage;
          if (nextAction.trim() !== crm.data.next_action) input.next_action = nextAction.trim();
          if (note.trim()) input.note = note.trim();
          save.mutate(input);
        }}>
          <fieldset disabled={save.isPending} className="grid min-w-0 gap-4 sm:grid-cols-2">
            <label className="text-sm font-medium text-slate-200">Status
              <select value={stage} onChange={(event) => { editing(); setStageDraft(event.target.value); }} className={fieldClass}>
                {!CRM_STAGES.some((value) => value === stage) && <option value={stage}>{crmStageLabel(stage)}</option>}
                {CRM_STAGES.map((value) => <option key={value} value={value}>{crmStageLabel(value)}</option>)}
              </select>
            </label>
            <label className="text-sm font-medium text-slate-200">Next action
              <input value={nextAction} onChange={(event) => { editing(); setActionDraft(event.target.value); }} placeholder="e.g. Call to discuss the proposal" className={fieldClass} />
              <span className="mt-1 block text-xs font-normal text-slate-400">Leave empty to clear the current next action.</span>
            </label>
            <label className="text-sm font-medium text-slate-200 sm:col-span-2">Add a note
              <textarea value={note} onChange={(event) => { editing(); setNote(event.target.value); }} rows={3} placeholder="Record a conversation, requirement or follow-up." className={`${fieldClass} resize-y`} />
              <span className="mt-1 block text-xs font-normal text-slate-400">Saved notes stay in the activity timeline.</span>
            </label>
          </fieldset>
          {save.isError && <p role="alert" className="mt-3 text-sm text-rose-300">Could not save CRM: {save.error.message}. Your edits are still here.</p>}
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <button type="submit" disabled={!changed || save.isPending} className="inline-flex min-h-11 items-center justify-center gap-2 rounded-lg bg-indigo-500 px-5 text-sm font-semibold text-white hover:bg-indigo-400 focus:outline-none focus:ring-2 focus:ring-indigo-300 focus:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50">
              {save.isPending ? <Spinner /> : <Save size={15} />}{save.isPending ? "Saving…" : "Save changes"}
            </button>
            <p role="status" className="crm-save-status text-sm text-slate-300">{saved && <Check size={14} aria-hidden="true" />}{saved ? "Changes saved" : changed ? "Unsaved changes" : ""}</p>
          </div>
        </form>

        <div className="crm-timeline mt-6 border-t border-white/10 pt-5">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-white"><Clock3 size={15} aria-hidden="true" /> Activity timeline <span className="directory-count">{crm.data.events.length}</span></h3>
          <p className="mt-1 text-xs text-slate-400">Latest status changes, notes and campaign activity.</p>
          {crm.data.events.length === 0 ? <p className="mt-4 text-sm text-slate-400">No activity yet. Save a status change, next action or note to start the timeline.</p> :
            <ol className="mt-4 max-h-96 space-y-3 overflow-y-auto pr-2" aria-label="CRM activity">
              {[...crm.data.events].reverse().map((event) => <li key={event.id} className="crm-event rounded-lg border border-white/10 bg-black/10 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
                  <span className="font-medium text-indigo-300">{event.kind === "status" ? "Status changed" : event.kind === "next_action" ? "Next action" : event.kind === "note" ? "Note" : event.kind.replace(/_/g, " ")}</span>
                  <time dateTime={Number.isNaN(parseUtc(event.created_at)) ? undefined : new Date(parseUtc(event.created_at)).toISOString()}>{formatTime(event.created_at)}</time>
                </div>
                <p className="mt-2 whitespace-pre-wrap break-words text-sm text-slate-100">{event.detail}</p>
                {event.username && <p className="mt-2 text-xs text-slate-400">By {event.username}</p>}
              </li>)}
            </ol>}
        </div>
        </div>
      </>}
    </section>
  );
}
