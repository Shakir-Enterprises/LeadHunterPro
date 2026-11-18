import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  Download,
  PhoneCall,
  Save,
  Search,
  StickyNote,
  Trash2,
  Voicemail,
  ChevronDown,
  BarChart3,
  ShieldCheck,
  X,
} from "lucide-react";
import { api } from "../api/client";
import { CopyButton } from "../components/CopyButton";
import { PageHeader } from "../components/PageHeader";
import { Select } from "../components/Select";
import { useAuth } from "../contexts/AuthContext";
import { US_STATE_CODES, US_STATES } from "../data/locations";
import { latestSheetOutcomes } from "../lib/phoneOutcomes";
import "../styles/directory.css";
import type {
  PhoneCallActivity,
  PhoneCallAction,
  PhoneLead,
  PhonePoolStats,
  PhoneSaved,
  PhoneSearchResult,
} from "../types";

/** The sheet endpoint's hard cap — also the honest "there may be more"
 *  threshold below. The backend default is the same number: the sheet is the
 *  user's own inventory and must never be silently cut short. */
const SHEET_LIMIT = 1000;
const ZOOM_WEB_APP = "https://app.zoom.us/wc";

/** ChromeOS's tel: handler offers to send the number to an Android phone.
 * Zoom's Android app does not expose a supported Zoom Phone dial link. Copy
 * synchronously before opening the HTTPS Zoom Web App; older Chrome
 * versions may lack navigator.clipboard or drop user activation after await. */
function copyPhoneForZoom(phone: string): boolean {
  const input = document.createElement("textarea");
  input.value = phone;
  input.style.position = "fixed";
  input.style.opacity = "0";
  document.body.appendChild(input);
  input.focus();
  input.select();
  try {
    return document.execCommand("copy");
  } finally {
    document.body.removeChild(input);
  }
}

/** +15039573452 -> (503) 957-3452 for display; raw E.164 for copy/tel links. */
function prettyPhone(e164: string): string {
  if (/^\+1(\d{10})$/.test(e164)) {
    const d = e164.slice(2);
    return `(${d.slice(0, 3)}) ${d.slice(3, 6)}-${d.slice(6)}`;
  }
  return e164 || "—";
}

type Tab = "sheet" | "leads" | "contacts" | "history";

const CALL_RESULT_LABELS: Record<string, string> = {
  not_interested: "Not interested",
  follow_up: "Follow up",
  no_answer: "No answer",
  hr: "HR",
  wrong_number: "Wrong number",
  no_longer_in_service: "No longer in service",
  not_exist: "Not exist",
};

/** A tiny inline note editor — one open at a time (a lead id or saved id). */
function NoteEditor({
  initial,
  onSave,
  onCancel,
  busy,
}: {
  initial: string;
  onSave: (note: string) => void;
  onCancel: () => void;
  busy?: boolean;
}) {
  const [text, setText] = useState(initial);
  return (
    <div className="flex items-center gap-2">
      <input
        autoFocus
        aria-label="Call note"
        disabled={busy}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && !busy) onSave(text);
          if (e.key === "Escape") onCancel();
        }}
        placeholder="Call note…"
        className="flex-1 min-w-[140px] bg-white/[0.04] border border-white/10 rounded-lg px-2.5 py-1.5 text-[12.5px] text-slate-200 focus:outline-none focus:border-indigo-500/50"
      />
      <button
        type="button"
        disabled={busy}
        onClick={() => onSave(text)}
        className="px-2 py-1.5 rounded-lg bg-indigo-500 hover:bg-indigo-400 text-white text-[12px] font-medium"
      >
        {busy ? "Saving…" : "Save"}
      </button>
      <button
        type="button"
        aria-label="Cancel note edit"
        disabled={busy}
        onClick={onCancel}
        className="px-2 py-1.5 rounded-lg border border-white/10 text-slate-400 hover:text-white text-[12px]"
      >
        <X size={15} aria-hidden="true" />
      </button>
    </div>
  );
}

/**
 * Phones screen (P3, calling workflow P7.5) — the Phones vertical's UI.
 *
 * A phone user searches TRADE-LESS: state + quantity is the whole form —
 * calling is about volume, so the sheet serves the pool's mixed trades and
 * every row carries its own trade. The serve is instant and exclusive (a
 * number on your sheet is on nobody else's).
 *
 * The calling workflow: work the sheet top to bottom — call the number,
 * then press ✓Lead (project doonga — saved to My Leads, number retired for
 * good), ☎Voicemail (parked 14/30/60 days, then recirculates; a 4th
 * voicemail retires it), 💾Store (keep as a contact), or 📝Note. The sheet
 * refreshes live, so the background email enricher fills the Email column
 * while you call.
 */
export default function Phones() {
  const { user } = useAuth();
  const isAdmin = Boolean(user?.is_admin);
  const isChromeOS = /\bCrOS\b/i.test(navigator.userAgent);
  const [chromeOSDial, setChromeOSDial] = useState<{ phone: string; copied: boolean } | null>(null);
  const dialHref = (phone: string) => isChromeOS ? ZOOM_WEB_APP : `zoomphonecall://${phone}`;

  const [stateName, setStateName] = useState(""); // full name; "" = any state
  const [target, setTarget] = useState(25);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [flash, setFlash] = useState("");
  const [result, setResult] = useState<PhoneSearchResult | null>(null);

  const [tab, setTab] = useState<Tab>("sheet");
  const [mine, setMine] = useState<PhoneLead[]>([]); // the call sheet
  const [saved, setSaved] = useState<PhoneSaved[]>([]); // leads + contacts
  const [stats, setStats] = useState<PhonePoolStats | null>(null);
  const [noteLeadId, setNoteLeadId] = useState<number | null>(null);
  const [noteSavedId, setNoteSavedId] = useState<number | null>(null);
  const [selectedDay, setSelectedDay] = useState(() => new Date().toISOString().slice(0, 10));
  const [activity, setActivity] = useState<PhoneCallActivity | null>(null);
  const [todayActivity, setTodayActivity] = useState<PhoneCallActivity | null>(null);
  const [activityDays, setActivityDays] = useState<string[]>([]);
  const [loadErrors, setLoadErrors] = useState({ sheet: "", saved: "", stats: "", activity: "" });
  const [loaded, setLoaded] = useState({ sheet: false, saved: false, stats: false, activity: false });
  const [noteSaving, setNoteSaving] = useState(false);
  const [pendingRows, setPendingRows] = useState<Set<string>>(() => new Set());
  const pendingRowRequests = useRef(new Set<string>());
  const searchPending = useRef(false);
  const statsRequest = useRef(0);
  const sheetRequest = useRef(0);
  const savedRequest = useRef(0);
  const activityRequest = useRef(0);
  const targetRef = useRef(target);
  const selectedDayRef = useRef(selectedDay);
  targetRef.current = target;
  selectedDayRef.current = selectedDay;

  function beginRowAction(key: string): boolean {
    if (pendingRowRequests.current.has(key)) return false;
    pendingRowRequests.current.add(key);
    setPendingRows(new Set(pendingRowRequests.current));
    setError("");
    return true;
  }

  function endRowAction(key: string) {
    pendingRowRequests.current.delete(key);
    setPendingRows(new Set(pendingRowRequests.current));
  }

  const stateCode = US_STATE_CODES[stateName] || "";
  //: Fresh numbers per state — "is location mein kitna naya data hai". A state
  //: missing from the map has nothing fresh (not "unknown").
  const freshByState = stats?.servable_by_state || {};
  const eligibleStates = stats?.eligible_states || [];
  const freshForPick = freshByState[stateCode] || 0;
  const remaining = stats?.daily_remaining;

  const refreshStats = useCallback(() => {
    const request = ++statsRequest.current;
    const requestedTarget = targetRef.current;
    const isCurrent = () => request === statsRequest.current && requestedTarget === targetRef.current;
    if (!Number.isInteger(requestedTarget) || requestedTarget < 1 || requestedTarget > 5000) return Promise.resolve();
    return api
      .phoneStats(requestedTarget)
      .then(data => { if (!isCurrent()) return; setStats(data); setLoadErrors(current => ({ ...current, stats: "" })); })
      .catch(error => { if (isCurrent()) setLoadErrors(current => ({ ...current, stats: error instanceof Error ? error.message : "Could not load phone availability." })); })
      .finally(() => { if (isCurrent()) setLoaded(current => ({ ...current, stats: true })); });
  }, [target]);

  useEffect(() => {
    if (!isAdmin && stats && stateName && !eligibleStates.includes(stateCode)) {
      setStateName("");
    }
  }, [isAdmin, stats, stateName, stateCode, eligibleStates]);

  const refreshMine = useCallback(() => {
    const request = ++sheetRequest.current;
    return api
      .phoneLeads({ limit: SHEET_LIMIT })
      .then(data => { if (request !== sheetRequest.current) return; setMine(data); setLoadErrors(current => ({ ...current, sheet: "" })); })
      .catch(error => { if (request === sheetRequest.current) setLoadErrors(current => ({ ...current, sheet: error instanceof Error ? error.message : "Could not load your call sheet." })); })
      .finally(() => { if (request === sheetRequest.current) setLoaded(current => ({ ...current, sheet: true })); });
  }, []);

  const refreshSaved = useCallback(() => {
    const request = ++savedRequest.current;
    return api
      .phoneSaved()
      .then(data => { if (request !== savedRequest.current) return; setSaved(data); setLoadErrors(current => ({ ...current, saved: "" })); })
      .catch(error => { if (request === savedRequest.current) setLoadErrors(current => ({ ...current, saved: error instanceof Error ? error.message : "Could not load saved leads and contacts." })); })
      .finally(() => { if (request === savedRequest.current) setLoaded(current => ({ ...current, saved: true })); });
  }, []);

  const refreshActivity = useCallback(() => {
    const request = ++activityRequest.current;
    const requestedDay = selectedDayRef.current;
    const isCurrent = () => request === activityRequest.current && requestedDay === selectedDayRef.current;
    const today = new Date().toISOString().slice(0, 10);
    return Promise.all([api.phoneActivity(requestedDay), requestedDay !== today ? api.phoneActivity() : Promise.resolve(null), api.phoneActivityDays()])
      .then(([data, currentDay, days]) => {
        if (!isCurrent()) return;
        setActivity(data); setTodayActivity(currentDay ?? data); setActivityDays(days);
        setLoadErrors(current => ({ ...current, activity: "" }));
      })
      .catch(error => { if (isCurrent()) setLoadErrors(current => ({ ...current, activity: error instanceof Error ? error.message : "Could not load calling activity." })); })
      .finally(() => { if (isCurrent()) setLoaded(current => ({ ...current, activity: true })); });
  }, [selectedDay]);

  useEffect(() => {
    refreshMine();
    refreshSaved();
    refreshStats();
    refreshActivity();
    return () => { activityRequest.current++; statsRequest.current++; sheetRequest.current++; savedRequest.current++; };
  }, [refreshMine, refreshSaved, refreshStats, refreshActivity]);

  // The background enricher stamps emails on claimed leads continuously —
  // poll so the Email column fills in live while the screen is open. The
  // Location counts ride along: they drop as numbers are served.
  useEffect(() => {
    const t = setInterval(() => {
      refreshMine();
      refreshStats();
      refreshActivity();
    }, 15000);
    return () => clearInterval(t);
  }, [refreshMine, refreshStats, refreshActivity]);

  const runSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (searchPending.current) return;
    if (!stateName) {
      setError("Pick a state first.");
      return;
    }
    const maxTarget = isAdmin ? 5000 : Math.min(1000, remaining ?? 600);
    if (!Number.isInteger(target) || target < 1 || target > maxTarget) {
      setError(maxTarget < 1 ? "Today's phone allowance has been used. Try again after the UTC reset." : `Choose a whole-number quantity between 1 and ${maxTarget}.`);
      return;
    }
    setError("");
    setFlash("");
    setLoading(true);
    searchPending.current = true;
    try {
      const res = await api.phoneSearch({ state: stateCode, target });
      setResult(res);
      setTab("sheet");
      await refreshMine();
      // The search just consumed numbers — the Location counts are stale now.
      await refreshStats();
    } catch (err: any) {
      setError(err?.message || "Phone search failed");
    } finally {
      setLoading(false);
      searchPending.current = false;
    }
  };

  // -- calling-workflow actions ------------------------------------------------

  const say = (msg: string) => {
    setFlash(msg);
    // The flash is transient feedback; actions already refreshed the lists.
    setTimeout(() => setFlash((cur) => (cur === msg ? "" : cur)), 6000);
  };

  const markLead = async (id: number) => {
    const key = `lead:${id}`;
    if (!beginRowAction(key)) return;
    try {
      await api.phoneMarkLead(id);
      say("✓ Lead saved — this number is yours and never served to anyone else.");
      setTab("leads");
    } catch (err: any) {
      setError(err?.message || "Could not mark the lead");
    } finally {
      await Promise.all([refreshMine(), refreshSaved(), refreshActivity()]);
      endRowAction(key);
    }
  };

  const markVoicemail = async (id: number) => {
    const key = `lead:${id}`;
    if (!beginRowAction(key)) return;
    try {
      const r = await api.phoneMarkVoicemail(id);
      say(
        r.retired
          ? "4th voicemail — number retired from the pool for good."
          : `Voicemail ${r.voicemail_count}/4 — parked ${r.cooldown_days} days, then it recirculates.`
      );
    } catch (err: any) {
      setError(err?.message || "Could not record the voicemail");
    } finally {
      await Promise.all([refreshMine(), refreshActivity()]);
      endRowAction(key);
    }
  };

  const storeContact = async (id: number) => {
    const key = `lead:${id}`;
    if (!beginRowAction(key)) return;
    try {
      await api.phoneStoreContact(id);
      say("💾 Contact stored in your account.");
      setTab("contacts");
    } catch (err: any) {
      setError(err?.message || "Could not store the contact");
    } finally {
      await Promise.all([refreshMine(), refreshSaved()]);
      endRowAction(key);
    }
  };

  const saveLeadNote = async (leadId: number, note: string) => {
    const key = `lead:${leadId}`;
    if (noteSaving || !beginRowAction(key)) return;
    setNoteSaving(true); setError("");
    try {
      await api.phoneNoteLead(leadId, note);
      setNoteLeadId(null);
      say("📝 Note saved (stored as a contact).");
      await refreshSaved();
    } catch (err: any) {
      setError(err?.message || "Could not save the note");
    } finally {
      setNoteSaving(false);
      endRowAction(key);
    }
  };

  const saveSavedNote = async (savedId: number, note: string) => {
    const key = `saved:${savedId}`;
    if (noteSaving || !beginRowAction(key)) return;
    setNoteSaving(true); setError("");
    try {
      await api.phoneSetSavedNote(savedId, note);
      setNoteSavedId(null);
      await refreshSaved();
    } catch (err: any) {
      setError(err?.message || "Could not save the note");
    } finally {
      setNoteSaving(false);
      endRowAction(key);
    }
  };

  const deleteSaved = async (savedId: number) => {
    const key = `saved:${savedId}`;
    if (!beginRowAction(key)) return;
    try {
      await api.phoneDeleteSaved(savedId);
      await refreshSaved();
    } catch (err: any) {
      setError(err?.message || "Could not delete");
    } finally {
      endRowAction(key);
    }
  };

  const recordEvent = async (
    id: number,
    action: Exclude<PhoneCallAction, "lead" | "voicemail">,
  ) => {
    const key = `lead:${id}`;
    const isOutcome = action !== "dialed" && action !== "copied";
    if (isOutcome && !beginRowAction(key)) return;
    try {
      await api.phoneRecordEvent(id, action);
      await refreshActivity();
      if (action === "wrong_number" || action === "no_longer_in_service" || action === "not_exist") {
        await refreshMine();
        say(`${CALL_RESULT_LABELS[action]} archived. It is off your sheet; admin can recover it.`);
      } else if (action !== "dialed" && action !== "copied") {
        say("Call outcome saved to your daily history.");
      }
    } catch (err: any) {
      setError(err?.message || "Could not save the call event");
    } finally {
      if (isOutcome) endRowAction(key);
    }
  };

  const recordSavedEvent = async (id: number, action: "dialed" | "copied") => {
    try {
      await api.phoneRecordSavedEvent(id, action);
      refreshActivity();
    } catch (err: any) {
      setError(err?.message || "Could not save the call event");
    }
  };

  const openChromebookZoom = (phone: string, record: (action: "dialed" | "copied") => void) => {
    if (!isChromeOS) { record("dialed"); return; }
    let copied = false;
    try { copied = copyPhoneForZoom(phone); } catch { /* The visible copy button remains available. */ }
    setChromeOSDial({ phone, copied });
    record(copied ? "copied" : "dialed");
  };

  // Live email state by lead id: a search result is a snapshot, but the
  // enrichment outcome arrives later — the polled my-leads rows are the
  // truth for any lead shown.
  const mineById = useMemo(() => {
    const m = new Map<number, PhoneLead>();
    mine.forEach((l) => m.set(l.id, l));
    return m;
  }, [mine]);

  const downloadCsv = () => {
    const rows: PhoneLead[] = mine;
    if (rows.length === 0) return;
    const header = "person,business,trade,phone,email,status,city,state,source";
    const lines = rows.map((l) =>
      [
        l.person_name, l.business_name, l.trade, l.phone, l.email,
        l.license_status, l.city, l.state, l.source,
      ]
        .map((v) => `"${(v || "").replace(/"/g, '""')}"`)
        .join(","),
    );
    const blob = new Blob([[header, ...lines].join("\n")], {
      type: "text/csv",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "call-sheet.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  const myLeads = saved.filter((s) => s.kind === "lead");
  const myContacts = saved.filter((s) => s.kind === "contact");
  const lastTouch = todayActivity?.events.find((e) => e.action === "dialed" || e.action === "copied");
  const sheetOutcomes = useMemo(
    () => latestSheetOutcomes(todayActivity?.events ?? []),
    [todayActivity],
  );
  const callMetrics = [
    ["Dial attempts", activity?.attempts ?? activity?.dialed ?? 0, "bg-indigo-400"],
    ["Leads", activity?.outcomes.lead ?? 0, "bg-emerald-400"],
    ["Voicemail", activity?.outcomes.voicemail ?? 0, "bg-amber-400"],
    ["Not interested", activity?.outcomes.not_interested ?? 0, "bg-rose-400"],
    ["Follow up", activity?.outcomes.follow_up ?? 0, "bg-sky-400"],
    ["Wrong number", activity?.outcomes.wrong_number ?? 0, "bg-orange-400"],
    ["No answer", activity?.outcomes.no_answer ?? 0, "bg-slate-400"],
  ] as const;
  const chartMax = Math.max(1, ...callMetrics.map(([, count]) => count));

  return (
    <div className="workspace-page phone-workspace">
      <div className="dashboard-hero"><PageHeader title="Call desk" subtitle="A place for your next conversation. Claim contractors, work your sheet and keep the outcome." /><div className="phone-header-actions"><span className="text-xs text-muted flex items-center gap-1.5"><ShieldCheck size={15} aria-hidden="true" />Exclusively assigned to you</span><button type="button" className="secondary-action" onClick={downloadCsv} disabled={mine.length === 0}><Download size={14} aria-hidden="true" />Export call sheet</button></div></div>
      {Object.entries(loadErrors).filter(([, message]) => message).map(([scope, message]) => <div key={scope} role="alert" className="directory-alert"><strong>{scope === "sheet" ? "Call sheet" : scope === "saved" ? "Saved leads and contacts" : scope === "stats" ? "Phone availability" : "Calling activity"} could not refresh.</strong> {message} <button type="button" className="underline" onClick={scope === "sheet" ? refreshMine : scope === "saved" ? refreshSaved : scope === "stats" ? refreshStats : refreshActivity}>Retry</button></div>)}
      {!loaded.sheet && <p role="status" className="directory-help">Loading your call sheet…</p>}

      {isChromeOS && chromeOSDial && <div role="status" className="rounded-lg border border-indigo-400/20 bg-indigo-500/10 px-4 py-3 text-xs text-slate-200">
        {chromeOSDial.copied ? "Number copied: " : "Copy this number: "}<strong className="select-all text-white">{chromeOSDial.phone}</strong>. Zoom Web App opens in a new tab. Select Phone and paste the number into its dial pad; you can also open your installed Zoom app and paste there.
        <button type="button" onClick={() => setChromeOSDial(null)} className="ml-3 text-slate-300 underline">Dismiss</button>
      </div>}
      {!isAdmin && <p className="text-sm text-slate-300" role="status">
        Today (UTC): <span className="font-semibold text-white">{remaining ?? "…"}</span> of {stats?.daily_limit ?? 600} phone numbers remaining.
        {remaining !== null && remaining !== undefined && target > remaining &&
          <span className="ml-2 text-amber-300">Reduce the request to {remaining} or less.</span>}
      </p>}


      <div className="call-desk-setup">
      {/* Claim a state-specific sheet, preserving the existing quota rules. */}
      <form
        onSubmit={runSearch}
        className="phone-request space-y-4"
      >
        <div className="mb-4 flex items-center gap-2"><Search size={17} className="text-accent" aria-hidden="true" /><div><h2 className="text-[15px] font-semibold text-ink">Add contractors to your desk</h2><p className="text-[12px] text-muted mt-1">Choose a state and the number of contractors to add.</p></div></div>
        <div className="grid gap-4 sm:grid-cols-[minmax(0,1fr)_180px]">
          <div>
            <label className="block text-[12px] text-slate-400 mb-1.5">
              State
            </label>
            <Select
              value={stateName}
              onChange={setStateName}
              options={[
                { value: "", label: "Select state…" },
                // The count next to each state is what would SERVE right now:
                // a state whose numbers are already on someone's sheet reads
                // "none" even though the pool file still holds them.
                ...US_STATES.filter((s) =>
                  isAdmin || ((remaining === null || remaining === undefined || target <= remaining) &&
                    eligibleStates.includes(US_STATE_CODES[s] || "")),
                ).map((s) => {
                  const fresh = freshByState[US_STATE_CODES[s] || ""] || 0;
                  return { value: s, label: isAdmin ? `${s} — ${fresh || "none"}` : s };
                }),
              ]}
              placeholder="Select state…"
              ariaLabel="State"
            />
            <p className="mt-1.5 text-[12px] text-slate-500">
              {isAdmin
                ? (!stateName ? `${stats?.servable_total ?? 0} fresh numbers across stocked states.` : `${stateName}: ${freshForPick} fresh numbers.`)
                : `Only states with at least ${target} available numbers are shown. Stock counts are admin-only.`}
            </p>
          </div>
          <div>
            <label htmlFor="phone-quantity" className="block text-[12px] text-slate-400 mb-1.5">
              Number of contractors
            </label>
            <input
              id="phone-quantity"
              name="phone-quantity"
              type="number"
              min={1}
              max={isAdmin ? 5000 : Math.min(1000, remaining ?? 600)}
              value={target}
              onChange={(e) => setTarget(Number(e.target.value) || 1)}
              className="w-full bg-white/[0.04] border border-white/10 rounded-lg px-3 py-2.5 text-[13px] text-slate-200 focus:outline-none focus:border-indigo-500/50"
            />
          </div>
        </div>

        {error && (
          <div role="alert" className="bg-red-500/10 border border-red-500/20 text-red-400 text-[13px] rounded-lg px-3 py-2">
            {error}
          </div>
        )}

        <div className="flex items-center gap-3">
          <button
            type="submit"
            disabled={loading || (!isAdmin && remaining !== null && remaining !== undefined && target > remaining)}
            className="flex items-center gap-2 px-4 py-2.5 rounded-lg bg-indigo-500 hover:bg-indigo-400 text-white text-[13px] font-medium transition-colors disabled:opacity-50"
          >
            <Search className="w-4 h-4" />
            {loading ? "Serving numbers…" : "Get numbers"}
          </button>
          <span className="text-[12px] text-slate-500">
            Available contractors are added to your sheet with their trade and source.
          </span>
        </div>
      </form>
      <aside className="call-desk-status" aria-label="Call desk overview">
        <div className="call-desk-status-title"><PhoneCall size={20} aria-hidden="true" /><div><h2>Your working sheet</h2><p>Each outcome stays with the contractor.</p></div></div>
      <div className="phone-summary"><button type="button" onClick={() => setTab("sheet")}><PhoneCall size={15} aria-hidden="true" /><strong>{mine.length}</strong>On your sheet</button><button type="button" onClick={() => setTab("leads")}><Check size={15} aria-hidden="true" /><strong>{myLeads.length}</strong>Saved leads</button><button type="button" onClick={() => setTab("contacts")}><Save size={15} aria-hidden="true" /><strong>{myContacts.length}</strong>Saved contacts</button><button type="button" onClick={() => setTab("history")}><BarChart3 size={15} aria-hidden="true" /><strong>{todayActivity?.unique_attempted ?? 0}</strong>Numbers worked today</button></div>
        <div className="call-desk-next"><span>Last number worked</span><strong>{lastTouch?.business_name || lastTouch?.phone || "Your next conversation starts here"}</strong><p>{lastTouch ? "Use Call History to review the conversation and its recorded outcome." : "Pick a contractor below, make the call, then record what happened."}</p></div>
      </aside>
      </div>

      {/* Honest serve telemetry + transient action feedback */}
      {result && (
        <div className="ui-panel bg-[#0D1017] border border-white/5 rounded-xl px-4 py-3 flex flex-wrap gap-x-6 gap-y-1.5 text-[12.5px] text-slate-400">
          <span>
            <span className="text-white font-medium">{result.leads.length}</span> number
            {result.leads.length === 1 ? "" : "s"} served
          </span>
          <span>
            <span className="text-white font-medium">{result.served_from_pool}</span> from
            pool (instant)
          </span>
          {result.coverage.length > 0 && (
            <span className="text-slate-500">sources: {result.coverage.join(", ")}</span>
          )}
          {result.reason && (
            <span className="w-full text-amber-400/90">{result.reason}</span>
          )}
        </div>
      )}
      {flash && (
        <div role="status" className="bg-emerald-500/10 border border-emerald-500/20 text-emerald-300 text-[13px] rounded-lg px-3 py-2">
          {flash}
        </div>
      )}

      <details className="ui-panel phone-progress"><summary className="flex items-center gap-2 px-5 py-4 text-[12px] font-semibold text-ink"><BarChart3 size={15} aria-hidden="true" />Daily calling activity<span className="ml-auto text-muted text-[12px] font-normal">View progress and outcomes</span><ChevronDown size={14} aria-hidden="true" /></summary>      <section className="border-t border-line p-5" aria-label="Daily calling progress">
        <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
          <div><h2 className="text-base font-semibold text-white">Daily calling progress</h2>
            <p className="text-xs text-slate-500">A number counts once per user each UTC day, whether copied or tapped to call. Repeat actions stay in call history.</p></div>
          <select aria-label="Progress date" value={selectedDay} onChange={(e) => {
            activityRequest.current++;
            setActivity(null);
            setLoaded(current => ({ ...current, activity: false }));
            setLoadErrors(current => ({ ...current, activity: "" }));
            setSelectedDay(e.target.value);
          }}
            className="rounded-lg border border-white/10 bg-[#151923] px-3 py-2 text-sm text-white">
            {[...new Set([selectedDay, new Date().toISOString().slice(0, 10), ...activityDays])].sort().reverse().map((day) =>
              <option key={day} value={day}>{day}</option>)}
          </select>
        </div>
        <p className="mb-3 text-[12px] text-slate-400" role="status">
          {!loaded.activity ? "Loading calling progress…" : activity ? `${activity.unique_attempted} unique numbers · ${activity.copied} copies · ${activity.zoom_clicks} call clicks` : "Calling progress could not be loaded. Use Retry above."}
        </p>
        {activity && <div className="grid gap-2">
          {callMetrics.map(([label, count, color]) => <div key={label} className="grid grid-cols-[110px_1fr_50px] items-center gap-3 text-xs">
            <span className="text-slate-400">{label}</span>
            <div className="h-2 rounded-full bg-white/[0.06]"><div className={`h-2 rounded-full ${color}`} style={{ width: `${Math.max(0, count / chartMax * 100)}%` }} /></div>
            <span className="text-right font-medium text-white">{count}</span>
          </div>)}
        </div>}
        {((activity?.outcomes.hr ?? 0) + (activity?.outcomes.no_longer_in_service ?? 0) + (activity?.outcomes.not_exist ?? 0)) > 0 && (
          <p className="mt-3 border-t border-white/10 pt-3 text-xs text-slate-400">
            Other results: HR {activity?.outcomes.hr ?? 0} · No longer in service {activity?.outcomes.no_longer_in_service ?? 0} · Not exist {activity?.outcomes.not_exist ?? 0}
          </p>
        )}
      </section></details>

      {/* Tabs: Call Sheet / My Leads / My Contacts */}
      <div className="phone-results overflow-hidden">
        <div className="phone-results-toolbar flex flex-wrap items-center justify-between px-5 border-b border-line">
          <div className="phone-tabs !mt-0 !border-b-0" aria-label="Phone workspace views">
            {(
              [
                ["sheet", "Call Sheet", mine.length],
                ["leads", "My Leads", myLeads.length],
                ["contacts", "My Contacts", myContacts.length],
                ["history", "Call History", activity?.events.length ?? 0],
              ] as [Tab, string, number][]
            ).map(([key, label, count]) => (
              <button
                key={key}
                type="button"
                aria-selected={tab === key}
                onClick={() => setTab(key)}
                className={`flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-[13px] font-medium transition-colors ${
                  tab === key
                    ? "bg-white/[0.06] text-white"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {label}
                <span className="text-slate-500 font-normal">({count})</span>
              </button>
            ))}
          </div>
          {tab === "sheet" && mine.length > 0 && (
            <button
              onClick={downloadCsv}
              className="flex items-center gap-1.5 text-[12px] text-slate-400 hover:text-white transition-colors"
            >
              <Download className="w-3.5 h-3.5" />
              CSV
            </button>
          )}
        </div>

        {/* A capped sheet says so out loud — the silent 200-row cut once hid
            49 claimed Texas numbers from the screen they were dialed from. */}
        {tab === "sheet" && mine.length >= SHEET_LIMIT && (
          <div className="px-4 py-2 text-[12px] text-amber-300/90 bg-amber-500/[0.06] border-b border-amber-500/10">
            Showing the first {SHEET_LIMIT} numbers — your sheet holds more.
            Filter by state to work through the rest.
          </div>
        )}

        {/* -- Call Sheet tab ------------------------------------------------- */}
        {tab === "sheet" && (
          !loaded.sheet ? <p role="status" className="directory-help p-5">Loading your call sheet…</p> : loadErrors.sheet && mine.length === 0 ? null : mine.length === 0 ? (
            <div className="px-4 py-10 text-center text-[13px] text-slate-500">
              {result
                ? "No numbers could be served for this search."
                : "Pick a state and get numbers — your claimed sheet appears here."}
            </div>
          ) : (            <div className="phone-table-scroll overflow-x-auto" role="region" tabIndex={0} aria-label="Call sheet, scroll for all columns">
              <table className="phone-table call-sheet-table w-full text-[12.5px]">
                <thead>
                  <tr className="text-slate-500 text-left border-b border-white/5">
                    <th className="px-4 py-2.5 font-medium">Name</th>
                    <th className="px-4 py-2.5 font-medium">#</th>
                    <th className="px-4 py-2.5 font-medium">Business</th>
                    <th className="px-4 py-2.5 font-medium">Trade</th>
                    <th className="px-4 py-2.5 font-medium">Phone</th>
                    <th className="px-4 py-2.5 font-medium">Email</th>
                    <th className="px-4 py-2.5 font-medium">Status</th>
                    <th className="px-4 py-2.5 font-medium">Call outcome</th>
                  </tr>
                </thead>
                <tbody>
                  {mine.map((l, index) => (
                    <tr key={l.id} className={`border-b border-white/[0.03] hover:bg-white/[0.02] ${lastTouch?.lead_id === l.id ? "bg-indigo-500/10" : ""}`}>
                      <td className="px-4 py-2.5 text-slate-300">{l.person_name || "—"}</td>
                      <td className="px-4 py-2.5 text-slate-500">{index + 1}</td>
                      <td className="px-4 py-2.5 text-slate-200">{l.business_name || "—"}</td>
                      <td className="px-4 py-2.5 text-slate-400 capitalize">{l.trade || "—"}</td>
                      <td className="px-4 py-2.5">
                        <span className="phone-number inline-flex items-center gap-1.5">
                          <a
                            href={dialHref(l.phone)}
                            title={isChromeOS ? "Copy number and open Zoom Phone in browser" : "Call in Zoom Phone (requires Zoom Phone on this device)"}
                            target={isChromeOS ? "_blank" : undefined}
                            rel={isChromeOS ? "noopener noreferrer" : undefined}
                            onClick={() => openChromebookZoom(l.phone, (action) => { void recordEvent(l.id, action); })}
                            className="inline-flex items-center gap-1 text-indigo-300 hover:text-indigo-200"
                          >
                            {prettyPhone(l.phone)} <PhoneCall className="h-3.5 w-3.5" aria-hidden="true" /><span className="sr-only">Call in Zoom Phone</span>
                          </a>
                          <CopyButton value={l.phone} label="phone" onCopied={() => { void recordEvent(l.id, "copied"); }} />
                          {lastTouch?.lead_id === l.id && <span className="text-[12px] text-indigo-300">Last {lastTouch.action}</span>}
                        </span>
                      </td>
                      <td className="px-4 py-2.5">
                        {/* The enrichment outcome: only an email literally seen
                            on the company's own site — never a mix-in from the
                            emails vertical, never a guess. */}
                        {(() => {
                          const live = mineById.get(l.id) ?? l;
                          if (live.email) {
                            return (
                              <span className="phone-number inline-flex items-center gap-1.5">
                                <a
                                  href={`mailto:${live.email}`}
                                  className="text-indigo-300 hover:text-indigo-200"
                                >
                                  {live.email}
                                </a>
                                <CopyButton value={live.email} label="email" />
                              </span>
                            );
                          }
                          if (live.email_status === "pending") {
                            return (
                              <span className="text-slate-500 italic">
                                finding…
                              </span>
                            );
                          }
                          return <span className="text-slate-600">—</span>;
                        })()}
                      </td>
                      <td className="px-4 py-2.5">
                        {l.license_status ? (
                          <span
                            className={
                              l.license_status === "ACTIVE"
                                ? "text-emerald-400"
                                : "text-amber-400/80"
                            }
                          >
                            {l.license_status}
                          </span>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td className="px-4 py-2.5">
                        {noteLeadId === l.id ? (
                          <NoteEditor
                            busy={noteSaving || pendingRows.has(`lead:${l.id}`)}
                            initial=""
                            onSave={(note) => saveLeadNote(l.id, note)}
                            onCancel={() => setNoteLeadId(null)}
                          />
                        ) : (
                          <fieldset disabled={pendingRows.has(`lead:${l.id}`)} aria-busy={pendingRows.has(`lead:${l.id}`)} className="m-0 min-w-0 border-0 p-0 flex flex-wrap items-center gap-1.5 disabled:opacity-60">
                            <button
                              title="Lead — person said a project is coming"
                              onClick={() => markLead(l.id)}
                              className="flex items-center gap-1 px-2 py-1 rounded-md bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25 text-[12px] font-medium"
                            >
                              <Check className="w-3 h-3" /> Lead
                            </button>
                            <button
                              title="Voicemail — park the number (recirculates after the cooldown)"
                              onClick={() => markVoicemail(l.id)}
                              className="flex items-center gap-1 px-2 py-1 rounded-md bg-amber-500/15 text-amber-300 hover:bg-amber-500/25 text-[12px] font-medium"
                            >
                              <Voicemail className="w-3 h-3" />
                              {l.voicemail_count > 0 ? `${l.voicemail_count}/4` : ""}
                            </button>
                            <button
                              title="Store as a contact in your account"
                              onClick={() => storeContact(l.id)}
                              className="flex items-center gap-1 px-2 py-1 rounded-md bg-indigo-500/15 text-indigo-300 hover:bg-indigo-500/25 text-[12px] font-medium"
                            >
                              <Save className="w-3 h-3" /> Store
                            </button>
                            <button
                              title="Add a call note"
                              onClick={() => setNoteLeadId(l.id)}
                              className="flex items-center gap-1 px-2 py-1 rounded-md bg-white/[0.06] text-slate-300 hover:bg-white/[0.12] text-[12px] font-medium"
                            >
                              <StickyNote className="w-3 h-3" /> Note
                            </button>
                            <select
                              aria-label={`Call result for ${l.business_name || l.person_name || prettyPhone(l.phone)}`}
                              value=""
                              onChange={(e) => {
                                const action = e.target.value as Exclude<PhoneCallAction, "lead" | "voicemail" | "dialed" | "copied">;
                                if (action) void recordEvent(l.id, action);
                              }}
                              className="min-h-11 max-w-[180px] rounded-lg border border-white/10 bg-[#151923] px-2.5 text-[12px] text-slate-200 focus:outline-none focus:ring-2 focus:ring-indigo-400"
                            >
                              <option value="">{sheetOutcomes.get(l.id) ? `Last: ${CALL_RESULT_LABELS[sheetOutcomes.get(l.id)!]}` : "Call result…"}</option>
                              <option value="not_interested">Not interested</option>
                              <option value="follow_up">Follow up</option>
                              <option value="no_answer">No answer</option>
                              <option value="hr">HR</option>
                              <option value="wrong_number">Wrong number · archive</option>
                              <option value="no_longer_in_service">No longer in service · archive</option>
                              <option value="not_exist">Not exist · archive</option>
                            </select>
                            {pendingRows.has(`lead:${l.id}`) && <span role="status" className="text-xs text-slate-400">Saving…</span>}
                          </fieldset>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )
        )}

        {/* -- My Leads / My Contacts tabs ------------------------------------ */}
        {tab === "history" && <div className="p-4 space-y-2">
          {loaded.activity && !loadErrors.activity && (activity?.events ?? []).length === 0 && <p className="text-sm text-slate-500">No recorded call activity on this date.</p>}
          {(activity?.events ?? []).map((event) => <div key={event.id} className="flex flex-wrap justify-between gap-2 border-b border-white/5 py-2 text-xs">
            <span className="text-slate-300">{event.business_name || event.person_name || "—"} · {prettyPhone(event.phone)} · {event.state}</span>
            <span className="text-slate-400">{CALL_RESULT_LABELS[event.action] || event.action.replace(/_/g, " ")} · {event.created_at.slice(11, 16)} UTC</span>
          </div>)}
        </div>}
        {(tab === "leads" || tab === "contacts") && (
          (() => {
            const rows = tab === "leads" ? myLeads : myContacts;
            if (!loaded.saved) return <p role="status" className="directory-help p-5">Loading saved leads and contacts…</p>;
            if (loadErrors.saved && !rows.length) return null;
            if (rows.length === 0) {
              return (
                <div className="px-4 py-10 text-center text-[13px] text-slate-500">
                  {tab === "leads"
                    ? "No leads yet. Choose Lead on the call sheet when someone says a project is coming."
                    : "No stored contacts yet. Choose Store or Note on the call sheet to keep a number."}
                </div>
              );
            }
            return (
              <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Saved phone leads and contacts">
                <table className="phone-table saved-phone-table w-full text-[12.5px]">
                  <thead>
                    <tr className="text-slate-500 text-left border-b border-white/5">
                      <th className="px-4 py-2.5 font-medium">Name</th>
                      <th className="px-4 py-2.5 font-medium">Business</th>
                      <th className="px-4 py-2.5 font-medium">Trade</th>
                      <th className="px-4 py-2.5 font-medium">Phone</th>
                      <th className="px-4 py-2.5 font-medium">Email</th>
                      <th className="px-4 py-2.5 font-medium">Status</th>
                      <th className="px-4 py-2.5 font-medium">Note</th>
                      <th className="px-4 py-2.5 font-medium"></th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((s) => (
                      <tr key={s.id} className="border-b border-white/[0.03] hover:bg-white/[0.02]">
                        <td className="px-4 py-2.5 text-slate-300">{s.person_name || "—"}</td>
                        <td className="px-4 py-2.5 text-slate-200">{s.business_name || "—"}</td>
                        <td className="px-4 py-2.5 text-slate-400 capitalize">{s.trade || "—"}</td>
                        <td className="px-4 py-2.5">
                          <span className="phone-number inline-flex items-center gap-1.5">
                            <a
                              href={dialHref(s.phone)}
                              title={isChromeOS ? "Copy number and open Zoom Phone in browser" : "Call in Zoom Phone (requires the Zoom app and Zoom Phone sign-in)"}
                              target={isChromeOS ? "_blank" : undefined}
                              rel={isChromeOS ? "noopener noreferrer" : undefined}
                              onClick={() => openChromebookZoom(s.phone, (action) => { void recordSavedEvent(s.id, action); })}
                              className="text-indigo-300 hover:text-indigo-200"
                            >
                              {prettyPhone(s.phone)}
                            </a>
                            <CopyButton value={s.phone} label="phone" onCopied={() => { void recordSavedEvent(s.id, "copied"); }} />
                          </span>
                        </td>
                        <td className="px-4 py-2.5">
                          {s.email ? (
                            <span className="phone-number inline-flex items-center gap-1.5">
                              <a
                                href={`mailto:${s.email}`}
                                className="text-indigo-300 hover:text-indigo-200"
                              >
                                {s.email}
                              </a>
                              <CopyButton value={s.email} label="email" />
                            </span>
                          ) : (
                            <span className="text-slate-600">—</span>
                          )}
                        </td>
                        <td className="px-4 py-2.5">
                          {s.license_status ? (
                            <span
                              className={
                                s.license_status === "ACTIVE"
                                  ? "text-emerald-400"
                                  : "text-amber-400/80"
                              }
                            >
                              {s.license_status}
                            </span>
                          ) : (
                            "—"
                          )}
                        </td>
                        <td className="px-4 py-2.5 max-w-[240px]">
                          {noteSavedId === s.id ? (
                            <NoteEditor
                              busy={noteSaving || pendingRows.has(`saved:${s.id}`)}
                              initial={s.note}
                              onSave={(note) => saveSavedNote(s.id, note)}
                              onCancel={() => setNoteSavedId(null)}
                            />
                          ) : (
                            <button
                              type="button"
                              disabled={pendingRows.has(`saved:${s.id}`)}
                              onClick={() => setNoteSavedId(s.id)}
                              className={`text-left ${
                                s.note
                                  ? "text-slate-300 hover:text-white"
                                  : "text-slate-500 italic hover:text-slate-300"
                              }`}
                            >
                              {s.note || "add note…"}
                            </button>
                          )}
                        </td>
                        <td className="px-4 py-2.5">
                          <button
                            type="button"
                            disabled={pendingRows.has(`saved:${s.id}`)}
                            aria-label={`Delete saved ${s.business_name || s.person_name || prettyPhone(s.phone)}`}
                            title="Delete from your account"
                            onClick={() => deleteSaved(s.id)}
                            className="p-1.5 rounded-md text-slate-500 hover:text-red-400 hover:bg-red-500/10 disabled:opacity-50"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          })()
        )}
      </div>
    </div>
  );
}
