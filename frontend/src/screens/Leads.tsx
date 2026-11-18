import { useCallback, useEffect, useLayoutEffect, useMemo, useState } from "react";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useLocation, useNavigationType, useSearchParams } from "react-router-dom";
import { ArrowDown, Check, ChevronDown, Download, CheckSquare, Flame, FolderOpen, Gauge, Inbox, Layers, Pencil, RefreshCw, Search, Settings2, Square, Sprout, Tag, Trash2, UserCheck, X } from "lucide-react";
import { api } from "../api/client";
import { PageHeader } from "../components/PageHeader";
import { Combobox, Select } from "../components/Select";
import { Spinner } from "../components/StatusChip";
import ManageMenu from "../components/ManageMenu";
import DeleteReasonDialog, { type DeleteReason } from "../components/DeleteReasonDialog";
import { DialogSurface } from "../components/DialogSurface";
import type { EvidenceFact } from "../types";
import { CRM_STAGES } from "../types";
import { crmStageBadge, crmStageLabel, recommendationBadge, recommendationLabel, scoreColor } from "../lib/format";
import { combineCsvExports, exportEmailBatches, organizeSelection } from "../lib/companyActions";
import { clearCompanyRefinements, isCompanyScoreValid } from "../lib/companyFilters";
import { leadListScrollTarget, rememberLeadListScroll, type ScrollLocation } from "../lib/workspaceScroll";
import "../styles/directory.css";

// Working-only (CLAUDE.md §1 honest leads): skip/junk dossiers are NOT leads —
// the user asked "frontend pr sirf working emails hi show ho". The backend
// already hides skip by default; removing the option here makes that airtight.
type RecFilter = "" | "contact_now" | "nurture";
type BoundFilter = "" | "true" | "false";
type RowDensity = "comfortable" | "compact";
const ROW_DENSITY_KEY = "leadhunter-company-row-density";

// The pinned workspace's main element is the actual scroll container.
function scrollEls(): HTMLElement[] {
  const main = document.getElementById("workspace-content");
  return main ? [main] : [];
}

function currentScrollTop(): number {
  return scrollEls().reduce((max, el) => Math.max(max, el.scrollTop), 0);
}

const VISITED_KEY = "leads-visited";
// The row the user opened LAST — a distinct "you were here" accent, so coming
// back answers "kis email par click kiya tha" at a glance.
const LAST_OPENED_KEY = "leads-last-opened";

function saveLeadsScroll(location: ScrollLocation) {
  rememberLeadListScroll(location, currentScrollTop());
}

function loadVisited(): Set<string> {
  try {
    const raw = localStorage.getItem(VISITED_KEY);
    return new Set(raw ? (JSON.parse(raw) as string[]) : []);
  } catch {
    return new Set();
  }
}

function loadLastOpened(): string {
  try {
    return localStorage.getItem(LAST_OPENED_KEY) ?? "";
  } catch {
    return "";
  }
}

export default function Leads() {
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const navigationType = useNavigationType();
  const navigate = useNavigate();
  const [rowDensity, setRowDensity] = useState<RowDensity>(() => {
    try { return localStorage.getItem(ROW_DENSITY_KEY) === "compact" ? "compact" : "comfortable"; }
    catch { return "comfortable"; }
  });
  function changeRowDensity(next: RowDensity) {
    setRowDensity(next);
    try { localStorage.setItem(ROW_DENSITY_KEY, next); } catch { /* Preferences still work when storage is unavailable. */ }
  }

  // The URL is the source of truth for filters (so Dashboard stat cards can
  // deep-link straight into a filtered view). Mutators rewrite the URL.
  const rec = (params.get("recommendation") as RecFilter) ?? "";
  const bound: BoundFilter =
    params.get("bound") === "true"
      ? "true"
      : params.get("bound") === "false"
        ? "false"
        : "";
  const scoreValue = params.get("min_score") ?? "";
  const minScore = isCompanyScoreValid(scoreValue) ? scoreValue : "";
  const [scoreDraft, setScoreDraft] = useState(scoreValue);
  useEffect(() => { setScoreDraft(scoreValue); }, [scoreValue]);
  const scoreInvalid = !isCompanyScoreValid(scoreDraft);
  const src = (params.get("source") ?? "").trim();
  const importId = (params.get("import_id") ?? "").trim();
  const q = (params.get("q") ?? "").trim().toLowerCase();
  const folder = (params.get("folder") ?? "").trim();
  const tag = (params.get("tag") ?? "").trim();
  const date = (params.get("date") ?? "").trim();
  const stage = (params.get("crm_status") ?? "").trim();
  // A date/tag search is GLOBAL (har folder me dhundhta hai) — no single place
  // is active in the rail while it runs, so the view honestly shows the cross-
  // place recall, not the Unfiled inbox.
  const inGlobalSearch = !folder && (!!date || !!tag || !!importId);

  function setRec(v: RecFilter) {
    const p = new URLSearchParams(params);
    if (v) p.set("recommendation", v);
    else p.delete("recommendation");
    setParams(p, { replace: true });
  }
  function setBound(v: BoundFilter) {
    const p = new URLSearchParams(params);
    if (v) p.set("bound", v);
    else p.delete("bound");
    setParams(p, { replace: true });
  }
  function setMinScore(v: string) {
    setScoreDraft(v);
    if (!isCompanyScoreValid(v)) return;
    const p = new URLSearchParams(params);
    if (v) p.set("min_score", v);
    else p.delete("min_score");
    setParams(p, { replace: true });
  }
  function setSource(v: string) {
    const p = new URLSearchParams(params);
    if (v) p.set("source", v);
    else p.delete("source");
    setParams(p, { replace: true });
  }
  function setFolder(v: string) {
    const p = new URLSearchParams(params);
    if (v) p.set("folder", v);
    else p.delete("folder");
    setParams(p, { replace: true });
  }
  function setTag(v: string) {
    const p = new URLSearchParams(params);
    if (v) p.set("tag", v);
    else p.delete("tag");
    setParams(p, { replace: true });
  }
  function setDate(v: string) {
    const p = new URLSearchParams(params);
    if (v) p.set("date", v);
    else p.delete("date");
    setParams(p, { replace: true });
  }
  function setStage(v: string) {
    const p = new URLSearchParams(params);
    if (v) p.set("crm_status", v);
    else p.delete("crm_status");
    setParams(p, { replace: true });
  }

  // Set a PLACE (folder) + optional tag ATOMICALLY in one URL write — chip
  // clicks must never leave a stale folder while a tag is applied (two separate
  // setters would race on the same base params). Date is cleared because a
  // place switch resets the cross-place recall too.
  function setPlace(folderValue: string, tagValue: string) {
    const p = new URLSearchParams(params);
    p.delete("import_id");
    if (folderValue) p.set("folder", folderValue);
    else p.delete("folder");
    if (tagValue) p.set("tag", tagValue);
    else p.delete("tag");
    p.delete("date");
    setParams(p, { replace: true });
  }
  const [manageOpen, setManageOpen] = useState(false);
  const [renamingFolder, setRenamingFolder] = useState("");
  const [folderNameDraft, setFolderNameDraft] = useState("");
  const [folderActionError, setFolderActionError] = useState("");
  const renameFolder = useMutation({
    mutationFn: ({ from, to }: { from: string; to: string }) =>
      api.renameOrganize("folder", from, to),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["folders"] });
      qc.invalidateQueries({ queryKey: ["dates"] });
    },
  });
  const deleteFolder = useMutation({
    mutationFn: (name: string) => api.clearOrganize("folder", name),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["folders"] });
      qc.invalidateQueries({ queryKey: ["dates"] });
    },
  });
  async function saveFolderRename() {
    const to = folderNameDraft.trim();
    if (!renamingFolder || !to) return;
    if (to === renamingFolder) { setRenamingFolder(""); return; }
    setFolderActionError("");
    try {
      await renameFolder.mutateAsync({ from: renamingFolder, to });
      setRenamingFolder("");
      setPlace(to, "");
    } catch (error) {
      setFolderActionError(error instanceof Error ? error.message : "Could not rename folder.");
    }
  }
  async function removeSelectedFolder() {
    if (!folder || folder === "*" || !window.confirm(`Delete "${folder}" folder? Its companies will remain in Inbox.`)) return;
    setFolderActionError("");
    try {
      await deleteFolder.mutateAsync(folder);
      setRenamingFolder("");
      setPlace("", "");
    } catch (error) {
      setFolderActionError(error instanceof Error ? error.message : "Could not delete folder.");
    }
  }

  // The Companies screen pages IN THE DATABASE (Phase 2 — server speed): the
  // backend filters, sorts and paginates in SQL, so only ONE page is downloaded
  // (never the whole store). q is answered server-side now, so the queryKey
  // carries it and the old client-side filter memo is gone.
  const PAGE = 100;
  const initialCampaignStatus = params.get("campaign_status");
  const [campaignPanelOpen, setCampaignPanelOpen] = useState(
    initialCampaignStatus !== null,
  );
  const [campaignView, setCampaignView] = useState<"all" | "sent" | "unsent" | "available">(
    initialCampaignStatus === "sent" || initialCampaignStatus === "unsent" || initialCampaignStatus === "available"
      ? initialCampaignStatus : "all",
  );
  const [campaignFocus, setCampaignFocus] = useState(0);
  const usageFilter = {
    import_id: importId || undefined,
    recommendation: rec || undefined,
    bound: bound === "" ? undefined : bound === "true",
    min_score: minScore === "" ? undefined : Number(minScore),
    source: src || undefined,
    folder: importId ? "*" : folder || undefined,
    tag: tag || undefined,
    date: date || undefined,
    crm_status: stage || undefined,
    q: q || undefined,
  };
  const pageQ = useInfiniteQuery({
    queryKey: ["leads", rec, bound, minScore, src, folder, tag, date, stage, q, importId, campaignView, campaignFocus],
    queryFn: ({ pageParam = 0 }) =>
      api.pageLeads({
        recommendation: rec || undefined,
        bound: bound === "" ? undefined : bound === "true",
        min_score: minScore === "" ? undefined : Number(minScore),
        source: src || undefined,
        import_id: importId || undefined,
        folder: importId ? "*" : folder || undefined,
        tag: tag || undefined,
        date: date || undefined,
        crm_status: stage || undefined,
        q: q || undefined,
        campaign_status: campaignView === "all" ? undefined : campaignView,
        campaign_id: campaignFocus || undefined,
        limit: PAGE,
        offset: pageParam,
      }),
    initialPageParam: 0,
    getNextPageParam: (lastPage, allPages) => {
      const loaded = allPages.reduce((n, p) => n + p.rows.length, 0);
      return loaded < lastPage.total ? loaded : undefined;
    },
  });
  const { isLoading, isError, error, isFetching, refetch } = pageQ;
  const leads = useMemo(
    () => pageQ.data?.pages.flatMap((p) => p.rows) ?? [],
    [pageQ.data],
  );
  const campaignUsageQ = useQuery({
    queryKey: ["leads-campaign-usage", rec, bound, minScore, src, folder, tag, date, stage, q, importId],
    queryFn: () => api.campaignUsage(usageFilter),
    staleTime: 15_000,
    enabled: campaignPanelOpen || campaignView !== "all",
  });
  const campaignDetails = campaignUsageQ.data?.details ?? {};
  const queuedEmails = useMemo(
    () => new Set(Object.entries(campaignDetails).filter(([, item]) => item.status === "unsent").map(([email]) => email)), [campaignUsageQ.data],
  );
  const emailedEmails = useMemo(
    () => new Set(Object.entries(campaignDetails).filter(([, item]) => item.status === "sent").map(([email]) => email)), [campaignUsageQ.data],
  );
  const visibleLeads = leads;
  // Honest total for the CURRENT filters (from X-Total-Count), so "Show more"
  // knows when it's done and the header can be accurate even on page 1.
  const totalLeads = pageQ.data?.pages[0]?.total ?? 0;

  // Stat-strip tallies — computed from the LOADED rows only (the backend
  // pages in SQL), so a filtered view with 500 matches still shows honest
  // numbers for the first page, never a fake full-store count.
  const contactNowCount = leads.filter((l) => l.recommendation === "contact_now").length;
  const nurtureCount = leads.filter((l) => l.recommendation === "nurture").length;
  const boundCount = leads.filter((l) => l.bound).length;
  const avgScore = leads.length ? leads.reduce((s, l) => s + l.score, 0) / leads.length : 0;

  // Any list-level filter on? Drives the "In this view" card's active state —
  // it is the one-click "reset everything" escape hatch.
  const anyFilterOn = !!(rec || bound || scoreValue || src || tag || date || stage || scoreInvalid);
  function clearFilters() {
    // The PLACE (folder) survives — it's where the user is browsing, not a
    // filter; only the row-level constraints reset.
    setScoreDraft("");
    setParams(clearCompanyRefinements(params), { replace: true });
  }

  // Folders catalog (Phase B.2) — persisted, empty-allowed clickable groups.
  // The filter + manage panel read from here so a folder exists BEFORE any
  // lead is in it ("pehle folder banao, phir leads move karo").
  const foldersQ = useQuery({
    queryKey: ["folders"],
    queryFn: () => api.listFolders(),
  });
  // Global extraction-date options (every dossier, folders included) — the
  // "kis tareekh ko kya nikla" dropdown reads from here, not the current page,
  // so a folderized lead's date stays selectable.
  const datesQ = useQuery({
    queryKey: ["dates"],
    queryFn: () => api.listDates(),
  });
  // Global tag COUNTS — one SQL GROUP BY via /leads/tags, so the tag chips +
  // Manage menu + tag dropdown never download the whole list just to tally
  // tags (the old tagsQ pulled folder="*" limit=1000). Shares the ["leads"]
  // prefix so organize/delete still auto-refreshes it.
  const tagsQ = useQuery({
    queryKey: ["leads", { scope: "org-tags" }],
    queryFn: () => api.listTags(),
  });
  const globalTagCounts = useMemo(() => {
    const m = new Map<string, number>();
    (tagsQ.data ?? []).forEach((t) => m.set(t.tag, t.count));
    return m;
  }, [tagsQ.data]);
  const globalTags = useMemo(() => [...globalTagCounts.keys()].sort(), [globalTagCounts]);
  // Every query-run source label — /leads/sources (the old sourceOptions read
  // them off the downloaded page; now they arrive complete in one call).
  const sourcesQ = useQuery({
    queryKey: ["sources"],
    queryFn: () => api.listSources(),
  });
  const sourceOptions = useMemo(() => sourcesQ.data ?? [], [sourcesQ.data]);

  const [expandedEmail, setExpandedEmail] = useState<string | null>(null);
  const detailQ = useQuery({
    queryKey: ["lead", expandedEmail],
    queryFn: () => (expandedEmail ? api.getLead(expandedEmail) : null),
    enabled: !!expandedEmail,
  });

  // --- Data management (user-controlled): users can dismiss junk/dead leads. ---
  const qc = useQueryClient();
  const [busyEmail, setBusyEmail] = useState<string | null>(null);
  const [junkNote, setJunkNote] = useState("");
  // Pending delete: a single email, or "*" for the whole bulk selection. The
  // reason dialog must answer BEFORE anything is deleted (mandatory reason).
  const [pendingDelete, setPendingDelete] = useState<string | null>(null);
  const [deleteError, setDeleteError] = useState("");
  const [bulkDeleteBusy, setBulkDeleteBusy] = useState(false);
  const del = useMutation({
    mutationFn: (v: { email: string; reason: DeleteReason }) =>
      api.deleteLead(v.email, v.reason),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["folders"] });
    },
  });
  const clearJunk = useMutation({
    mutationFn: () => api.clearJunk(),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["folders"] });
      setJunkNote(
        res.removed > 0
          ? `Clear junk: ${res.removed} dead/junk lead(s) removed.`
          : "Clear junk: koi junk lead nahi mili (sab actionable hain).",
      );
    },
  });

  function handleDelete(email: string) {
    if (selectionBusy) return;
    setDeleteError("");
    setPendingDelete(email); // the mandatory-reason dialog decides from here
  }

  async function confirmDelete(reason: DeleteReason) {
    setDeleteError("");
    if (pendingDelete === "*") {
      // Bulk: the chosen reason applies to every selected lead.
      const emails = [...selected];
      if (emails.length > 0) {
        setBulkDeleteBusy(true);
        try {
          const results = await Promise.allSettled(
            emails.map((email) => api.deleteLead(email, reason)),
          );
          const failed = emails.filter((_, index) => results[index].status === "rejected");
          setSelected(new Set(failed));
          if (failed.length) {
            setDeleteError(`${emails.length - failed.length} deleted. ${failed.length} failed and remain selected. Retry or close this dialog.`);
            return;
          }
        } finally {
          setBulkDeleteBusy(false);
          qc.invalidateQueries({ queryKey: ["leads"] });
          qc.invalidateQueries({ queryKey: ["folders"] });
        }
      }
      setPendingDelete(null);
      return;
    }
    if (pendingDelete) {
      setBusyEmail(pendingDelete);
      try {
        await del.mutateAsync({ email: pendingDelete, reason });
      } catch (error) {
        setDeleteError(error instanceof Error ? error.message : "Could not delete this company. Try again.");
        return;
      } finally {
        setBusyEmail(null);
      }
      setPendingDelete(null);
    }
  }

  async function handleClearJunk() {
    if (!window.confirm("Saari junk leads delete karein?\n\nIska matlab: hidden skip/dead-domain dossiers (jinke paas dead domain, non-construction, ya score < 3.0 hain) remove ho jayengi.")) {
      return;
    }
    setJunkNote("");
    try { await clearJunk.mutateAsync(); }
    catch (error) { setJunkNote(error instanceof Error ? error.message : "Could not clear junk. Try again."); }
  }

  // --- Organization (Phase B): folders + tags per lead, bulk assign, manage. ---
  const organize = useMutation({
    mutationFn: (v: { email: string; folder: string; tags: string[] }) =>
      api.organizeLead(v.email, { folder: v.folder, tags: v.tags }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["folders"] }); // folder counts changed
    },
  });

  const [editEmail, setEditEmail] = useState<string | null>(null);
  const [editFolder, setEditFolder] = useState("");
  const [editTags, setEditTags] = useState("");
  const [editError, setEditError] = useState("");
  function startEdit(email: string) {
    if (selectionBusy) return;
    const lead = leads.find((l) => l.email === email);
    setEditEmail(email);
    setEditError("");
    setEditFolder(lead?.folder ?? "");
    setEditTags((lead?.tags ?? []).join(", "));
  }
  async function saveEdit() {
    if (!editEmail) return;
    const tags = editTags.split(",").map((s) => s.trim()).filter(Boolean);
    setEditError("");
    try {
      await organize.mutateAsync({ email: editEmail, folder: editFolder.trim(), tags });
      setEditEmail(null);
    } catch (error) { setEditError(error instanceof Error ? error.message : "Could not organize this company. Try again."); }
  }

  const [bulkFolder, setBulkFolder] = useState("");
  const [bulkTagsIn, setBulkTagsIn] = useState("");
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkNotice, setBulkNotice] = useState("");
  const [bulkHasError, setBulkHasError] = useState(false);
  const [bulkFailures, setBulkFailures] = useState<{ email: string; message: string }[]>([]);
  async function applyBulk() {
    if (selected.size === 0 || bulkBusy) return;
    const addTags = bulkTagsIn.split(",").map((s) => s.trim()).filter(Boolean);
    const folderToSet = bulkFolder.trim();
    setBulkBusy(true);
    setBulkNotice("");
    setBulkHasError(false);
    setBulkFailures([]);
    try {
      const emails = [...selected];
      const result = await organizeSelection({
        emails, folder: folderToSet || undefined, addTags, onlyAvailable: campaignView === "available",
        bulk: batch => api.organizeLeadsBulk({ emails: batch, ...(folderToSet ? { folder: folderToSet } : {}), add_tags: addTags, only_campaign_available: campaignView === "available" }),
        metadata: api.getLead, organize: api.organizeLead, campaignRecipients: api.campaignRecipientStatus,
        progress: (completed, total) => setBulkNotice(`Organizing ${completed} of ${total} selected companies…`),
      });
      setBulkNotice(`${result.updated} company update(s) saved${result.skipped.length ? ` · ${result.skipped.length} already in campaigns skipped` : ""}${result.failed.length ? ` · ${result.failed.length} failed (still selected to retry)` : ""}.`);
      setBulkHasError(result.failed.length > 0);
      setBulkFailures(result.failed);
      setSelected(new Set(result.failed.map(row => row.email)));
      qc.invalidateQueries({ queryKey: ["leads"] });
      qc.invalidateQueries({ queryKey: ["folders"] });
      if (result.failed.length === 0) {
        setBulkFolder("");
        setBulkTagsIn("");
      }
    } catch (error) {
      setBulkNotice(error instanceof Error ? error.message : "Folder update failed. Selection is still saved.");
      setBulkHasError(true);
    } finally {
      setBulkBusy(false);
    }
  }

  function handleBulkDelete() {
    if (selected.size === 0 || selectionBusy) return;
    setDeleteError("");
    setPendingDelete("*"); // bulk marker — dialog asks ONE reason for all
  }

  // Folder/tag rename + delete + new-folder creation live in the ⚙ Manage
  // dropdown (each label row has its own ✏️/🗑 buttons); browsing lives in the
  // chip bar above the table.

  // Folder + tag names for the assign inputs' datalists (the catalog feeds the
  // bulk bar + row editor suggestions; the sidebar renders the rail itself).
  const catalog = foldersQ.data;
  const folderList = useMemo(
    () => (catalog?.folders ?? []).slice().sort((a, b) => a.name.localeCompare(b.name)),
    [catalog],
  );
  // Tag counts/options for the Tag dropdown + tag datalist — GLOBAL now (the
  // /leads/tags group), so the dropdown lists ALL tags, not just the current
  // page (the old page-derived map hid tags once paging arrived).
  const tagCounts = globalTagCounts;
  const uniqueTags = useMemo(() => [...globalTagCounts.keys()].sort(), [globalTagCounts]);
  // Distinct extraction dates — GLOBAL (every dossier, folders included). The
  // loaded page is the fallback so the dropdown is never empty while the
  // catalog is still loading.
  const uniqueDates = useMemo(() => {
    const fromApi = datesQ.data ?? [];
    if (fromApi.length > 0) return fromApi;
    return [...new Set(leads.map((l) => l.created_at).filter(Boolean))].sort(
      (a, b) => b.localeCompare(a),
    );
  }, [datesQ.data, leads]);

  // --- Selection state ---
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const selectionBusy = bulkBusy || bulkDeleteBusy;
  const allVisibleSelected = visibleLeads.length > 0 && visibleLeads.every((lead) => selected.has(lead.email));

  function toggleSelect(email: string) {
    if (selectionBusy) return;
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(email)) next.delete(email);
      else next.add(email);
      return next;
    });
  }

  function toggleSelectAll() {
    if (selectionBusy) return;
    setSelected((previous) => {
      const next = new Set(previous);
      if (visibleLeads.every((lead) => next.has(lead.email))) {
        visibleLeads.forEach((lead) => next.delete(lead.email));
      } else {
        visibleLeads.forEach((lead) => next.add(lead.email));
      }
      return next;
    });
  }

  // --- Visited marker + last-opened accent + scroll restoration ---
  const [visited, setVisited] = useState<Set<string>>(loadVisited);
  const [lastOpened, setLastOpened] = useState<string>(loadLastOpened);

  function markVisited(email: string) {
    setLastOpened(email);
    try {
      localStorage.setItem(LAST_OPENED_KEY, email);
    } catch {
      /* best-effort */
    }
    setVisited((prev) => {
      if (prev.has(email)) return prev;
      const next = new Set(prev);
      next.add(email);
      try {
        localStorage.setItem(VISITED_KEY, JSON.stringify([...next]));
      } catch {
        /* best-effort */
      }
      return next;
    });
  }

  // Returning from a lead detail: put the list back exactly where the user
  // clicked. It RETRIES across frames because the browser clamps scrollTop to
  // the current content height — on mount the table is often still shorter than
  // the target (refetch, wrapped rows), so a single assignment lands short.
  useLayoutEffect(() => {
    const target = leadListScrollTarget(location, navigationType);
    if (isLoading || target === null || location.hash) return;
    let frames = 0;
    let raf = 0;
    const apply = () => {
      scrollEls().forEach((el) => {
        el.scrollTop = target;
      });
      // Stop as soon as it holds; keep trying while the list is still growing.
      if (Math.abs(currentScrollTop() - target) > 2 && frames++ < 60) {
        raf = requestAnimationFrame(apply);
      }
    };
    apply();
    return () => cancelAnimationFrame(raf);
  }, [isLoading, location.pathname, location.search, location.hash, location.key, navigationType]);

  const [exportBusy, setExportBusy] = useState(false);
  const [exportError, setExportError] = useState("");
  // Resolve the exact current audience through the paged list API. The legacy
  // CSV endpoint does not understand import, CRM-stage or campaign filters.
  const exportRows = useCallback(async (emails: string[], filename: string) => {
    if (!emails.length) throw new Error("There are no matching companies to export.");
    const parts: string[] = [];
    for (const batch of exportEmailBatches(emails)) {
      const csv = await api.exportCsvData({ emails: batch, folder: "*" });
      parts.push(csv);
    }
    downloadCsvText(combineCsvExports(parts), filename);
  }, []);

  const exportSelected = useCallback(async () => {
    if (!selected.size || exportBusy) return;
    setExportBusy(true); setExportError("");
    try { await exportRows([...selected], `leads-selected-${selected.size}.csv`); }
    catch (error) { setExportError((error as Error).message || "Could not export your selected companies. Try again."); }
    finally { setExportBusy(false); }
  }, [selected, exportBusy, exportRows]);

  const exportAll = useCallback(async () => {
    if (exportBusy) return;
    setExportBusy(true); setExportError("");
    try {
      const emails = new Set<string>();
      let offset = 0;
      while (true) {
        const page = await api.pageLeads({
          recommendation: rec || undefined, bound: bound === "" ? undefined : bound === "true",
          min_score: minScore === "" ? undefined : Number(minScore), source: src || undefined,
          import_id: importId || undefined, folder: importId ? "*" : folder || undefined,
          tag: tag || undefined, date: date || undefined, crm_status: stage || undefined,
          q: q || undefined, campaign_status: campaignView === "all" ? undefined : campaignView,
          campaign_id: campaignFocus || undefined, limit: 500, offset,
        });
        page.rows.forEach(row => emails.add(row.email));
        offset += page.rows.length;
        if (!page.rows.length || offset >= page.total) break;
      }
      await exportRows([...emails], `leads-${rec || "all"}.csv`);
    } catch (error) { setExportError((error as Error).message || "Could not export this view. Try again."); }
    finally { setExportBusy(false); }
  }, [rec, folder, tag, date, src, bound, minScore, q, importId, stage, campaignView, campaignFocus, exportBusy, exportRows]);


  return (
    <div className="workspace-page companies-page">
      <div className="directory-heading flex items-center justify-between flex-wrap gap-3">
        <PageHeader
          eyebrow="Company workspace"
          title={q ? `Results for "${params.get("q")}"` : importId ? "File research leads" : "Companies"}
          subtitle="Your company ledger. Follow the evidence, choose the right relationship stage and move the next conversation forward."
        />
        <div className="directory-actions flex flex-wrap items-center gap-2">
          {selected.size > 0 && (
            <button
              onClick={exportSelected}
              disabled={exportBusy}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-[13px] font-medium text-white hover:bg-indigo-500"
            >
              <Download className="w-4 h-4" />
              Export Selected ({selected.size})
            </button>
          )}
          <button
            onClick={exportAll}
            disabled={exportBusy}
            className="inline-flex items-center gap-2 rounded-lg border border-white/5 px-4 py-2 text-[13px] text-slate-300 hover:bg-white/[0.04]"
          >
            {exportBusy ? <Spinner className="w-4 h-4" /> : <Download className="w-4 h-4" />} {exportBusy ? "Preparing export…" : "Export this view"}
          </button>
          <button
            onClick={handleClearJunk}
            disabled={selectionBusy || clearJunk.isPending}
            className="inline-flex items-center gap-2 rounded-lg border border-rose-400/20 bg-rose-500/10 px-4 py-2 text-[13px] text-rose-300 hover:bg-rose-500/20 disabled:opacity-50"
          >
            {clearJunk.isPending ? <Spinner className="h-4 w-4" /> : <Trash2 className="w-4 h-4" />}
            Clear junk
          </button>
        </div>
      </div>

      {exportError && <p role="alert" className="directory-alert">{exportError}</p>}

      {/* Quick filters use actual loaded research and full matching totals.
          EVERY card acts on click: In-this-view resets the filters, the
          others toggle their filter (second click turns it off). Counts are
          from the loaded rows; "loaded" appears when the server total is
          larger (honest paging). */}
      {!isLoading && leads.length > 0 && (
        <div className="company-summary-strip" aria-label="Company overview and quick filters">
          <StatMini
            label="Companies in this view"
            value={totalLeads.toLocaleString()}
            sub={leads.length < totalLeads ? `${leads.length} loaded — Show more for the rest` : "all loaded"}
            icon={Layers}
            active={anyFilterOn}
            onClick={clearFilters}
          />
          <StatMini
            label="Ready to contact"
            value={contactNowCount.toLocaleString()}
            sub={`${pctOf(contactNowCount, leads.length)} of loaded`}
            icon={Flame}
            tint="emerald"
            active={rec === "contact_now"}
            onClick={() => setRec(rec === "contact_now" ? "" : "contact_now")}
          />
          <StatMini
            label="Nurture"
            value={nurtureCount.toLocaleString()}
            sub={`${pctOf(nurtureCount, leads.length)} of loaded`}
            icon={Sprout}
            tint="amber"
            active={rec === "nurture"}
            onClick={() => setRec(rec === "nurture" ? "" : "nurture")}
          />
          <StatMini
            label="Average potential"
            value={avgScore.toFixed(1)}
            sub={`${pctOf(boundCount, leads.length)} decision-maker bound`}
            icon={bound === "true" ? UserCheck : Gauge}
            tint="indigo"
            active={bound === "true"}
            onClick={() => setBound(bound === "true" ? "" : "true")}
          />
        </div>
      )}

      <div className="company-workbench">
      <aside className="company-collections" aria-label="Company collections and filters">
      <details open className="company-library" aria-label="Company folders and tags">
      <summary className="directory-section-heading"><FolderOpen size={16} aria-hidden="true" /><h2>Collections</h2><span>Folders &amp; tags</span><ChevronDown size={16} className="collection-disclosure" aria-hidden="true" /></summary>
      <div className="collection-row flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
        <PlaceChip
          active={folder === "" && !tag && !date && !importId}
          icon={<Inbox className="w-3.5 h-3.5" />}
          onClick={() => setPlace("", "")}
          title="Companies that have not been filed in a folder"
        >
          Inbox <span className="font-semibold">{catalog?.unfiled ?? 0}</span>
        </PlaceChip>
        <PlaceChip
          active={folder === "*" && !importId}
          icon={<Layers className="w-3.5 h-3.5" />}
          onClick={() => setPlace("*", "")}
          title="All companies from your inbox and folders"
        >
          All <span className="font-semibold">{catalog?.total ?? 0}</span>
        </PlaceChip>
        </div>
        {folder !== "" && folder !== "*" && folderList.some((f) => f.name === folder) && (
          <div className="ml-auto flex shrink-0 items-center gap-1.5" aria-label={`Actions for ${folder} folder`}>
            {renamingFolder === folder ? (
              <>
                <input autoFocus aria-label="New folder name" value={folderNameDraft} onChange={(e) => setFolderNameDraft(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void saveFolderRename(); if (e.key === "Escape") setRenamingFolder(""); }} className="min-h-10 w-28 rounded-lg border border-white/10 bg-white/[0.06] px-2 text-xs text-white outline-none focus:ring-2 focus:ring-indigo-500/50 sm:w-40" />
                <button type="button" aria-label="Save folder name" disabled={!folderNameDraft.trim() || renameFolder.isPending} onClick={() => void saveFolderRename()} className="inline-flex min-h-10 items-center gap-1 rounded-lg border border-indigo-400/40 px-2.5 text-xs text-indigo-200 disabled:opacity-50"><Check className="h-3.5 w-3.5" /> Save</button>
                <button type="button" aria-label="Cancel rename" onClick={() => setRenamingFolder("")} className="inline-flex min-h-10 min-w-10 items-center justify-center rounded-lg border border-white/10 text-slate-300"><X className="h-3.5 w-3.5" /></button>
              </>
            ) : (
              <>
                <button type="button" onClick={() => { setRenamingFolder(folder); setFolderNameDraft(folder); setFolderActionError(""); }} className="inline-flex min-h-10 items-center gap-1.5 rounded-lg border border-white/10 px-3 text-xs font-medium text-slate-200 hover:bg-white/5"><Pencil className="h-3.5 w-3.5" /> Rename</button>
                <button type="button" disabled={deleteFolder.isPending} onClick={() => void removeSelectedFolder()} className="inline-flex min-h-10 items-center gap-1.5 rounded-lg border border-rose-400/25 px-3 text-xs font-medium text-rose-200 hover:bg-rose-500/10 disabled:opacity-50"><Trash2 className="h-3.5 w-3.5" /> Delete</button>
              </>
            )}
          </div>
        )}
      </div>
      <div className="collection-row flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5">
          <span className="collection-label">Folders</span>
          {folderList.length === 0 && <span className="text-xs text-slate-500">No folders yet</span>}
          {folderList.map((f) => (
          <PlaceChip
            key={f.name}
            active={folder === f.name}
            icon={<FolderOpen className="w-3.5 h-3.5" />}
            onClick={() => setPlace(f.name, "")}
            title={`${f.name} folder ke saare leads`}
          >
            {f.name} <span className="font-semibold">{f.count}</span>
          </PlaceChip>
          ))}
        </div>
      </div>
      {folderActionError && <p role="alert" className="mt-1 text-xs text-rose-300">{folderActionError}</p>}
      <div className="collection-row flex flex-wrap items-center gap-1.5">
        <span className="collection-label">Tags</span>
        {globalTags.length === 0 && <span className="text-xs text-slate-500">No tags yet</span>}
        {globalTags.map((t) => (
          <PlaceChip
            key={t}
            active={tag === t && !folder && !date}
            icon={<Tag className="w-3.5 h-3.5" />}
            onClick={() => setPlace("", t)}
            title={`${t} tag wali saari leads (har folder me)`}
          >
            {t} <span className="font-semibold">{globalTagCounts.get(t) ?? 0}</span>
          </PlaceChip>
        ))}
        <div className="relative ml-auto">
          <button
            onClick={() => setManageOpen((o) => !o)}
            title="Naya folder, rename, delete — saari organization"
            className="inline-flex items-center gap-1.5 rounded-full border border-white/5 bg-white/[0.03] px-3 py-1.5 text-[12.5px] text-slate-300 hover:bg-white/[0.06] hover:text-slate-100"
          >
            <Settings2 size={14} aria-hidden="true" /> Manage collections
          </button>
          <ManageMenu
            open={manageOpen}
            onClose={() => setManageOpen(false)}
            catalog={catalog}
            tagCounts={globalTagCounts}
            activeFolder={folder}
            onSelectFolder={(v) => setPlace(v, "")}
          />
        </div>
      </div>
      </details>
      {/* Filters */}
      <section className="company-filters" aria-label="Company filters">
      <div className="directory-section-heading"><Search size={16} aria-hidden="true" /><h2>Refine this view</h2><span>Filter by opportunity, research date or relationship stage</span></div>
      <div className="filter-grid">
        <Filter>
          <span className={labelCls}>Recommendation</span>
          <Select
            className="w-36"
            ariaLabel="Recommendation"
            value={rec}
            onChange={(v) => setRec(v as RecFilter)}
            options={[
              { value: "", label: "Actionable" },
              { value: "contact_now", label: "Contact Now" },
              { value: "nurture", label: "Nurture" },
            ]}
          />
        </Filter>
        <Filter>
          <span className={labelCls}>Decision-maker</span>
          <Select
            className="w-32"
            ariaLabel="Decision-maker binding"
            value={bound}
            onChange={(v) => setBound(v as BoundFilter)}
            options={[
              { value: "", label: "All" },
              { value: "true", label: "Bound" },
              { value: "false", label: "Unbound" },
            ]}
          />
        </Filter>
        <Filter>
          <span className={labelCls}>Min score</span>
          <input
            type="number"
            aria-label="Minimum potential score"
            min={0}
            max={10}
            step="any"
            value={scoreDraft}
            onChange={(e) => setMinScore(e.target.value)}
            aria-invalid={scoreInvalid || undefined}
            aria-describedby={scoreInvalid ? "company-score-error" : undefined}
            placeholder="Any"
            className={`${selectCls} w-24`}
          />
          {scoreInvalid && <small id="company-score-error" role="status" className="company-score-error">Enter a score from 0 to 10.</small>}
        </Filter>
        <Filter>
          <span className={labelCls}>Run / source</span>
          <Select
            className="w-52"
            ariaLabel="Research run or source"
            value={src}
            onChange={setSource}
            placeholder="All runs"
            options={[{ value: "", label: "All runs" }, ...sourceOptions.filter(Boolean).map((s) => ({ value: s, label: s }))]}
          />
        </Filter>
        <Filter>
          <span className={labelCls}>Tag</span>
          <Select
            className="w-44"
            ariaLabel="Company tag"
            value={tag}
            onChange={setTag}
            placeholder="All"
            options={[{ value: "", label: "All tags" }, ...uniqueTags.map((t) => ({
              value: t,
              label: `${t} (${tagCounts.get(t)})`,
            }))]}
          />
        </Filter>
        <Filter>
          <span className={labelCls}>Extracted</span>
          <Select
            className="w-40"
            ariaLabel="Research date"
            value={date}
            onChange={setDate}
            placeholder="All dates"
            options={[{ value: "", label: "All dates" }, ...uniqueDates.map((d) => ({ value: d, label: fmtDate(d) }))]}
          />
        </Filter>
        <Filter>
          <span className={labelCls}>Stage</span>
          <Select
            className="w-40"
            ariaLabel="Relationship stage"
            value={stage}
            onChange={setStage}
            placeholder="All stages"
            options={[{ value: "", label: "All stages" }, ...CRM_STAGES.map((s) => ({ value: s, label: crmStageLabel(s) }))]}
          />
        </Filter>
        <button
          onClick={() => refetch()}
          className="rounded-lg border border-white/5 px-3 py-2 text-[13px] text-slate-300 hover:bg-white/[0.04] inline-flex items-center gap-1"
        >
          {isFetching ? <Spinner className="h-4 w-4" /> : <RefreshCw size={14} />} Refresh
        </button>
        {anyFilterOn && (
          <button
            type="button"
            onClick={clearFilters}
            className="inline-flex items-center gap-1 rounded-lg border border-white/5 px-3 py-2 text-[13px] text-slate-400 hover:text-slate-200 hover:bg-white/[0.04]"
          >
            <X className="w-3.5 h-3.5" /> Clear filters
          </button>
        )}
      </div>
      </section>
      </aside>
      <section className="company-ledger" aria-label="Matching company research">
      <button type="button" onClick={() => setCampaignPanelOpen((open) => !open)} aria-expanded={campaignPanelOpen} aria-controls="companies-campaign-status"
        className="company-campaign-toggle mt-4 inline-flex min-h-11 items-center gap-2 rounded-lg border border-white/10 bg-white/[0.04] px-4 text-[13px] font-medium text-slate-100 hover:bg-white/[0.08]">
        Campaign status{campaignView !== "all" ? ` · ${campaignView === "unsent" ? "Not sent" : campaignView === "available" ? "Available" : "Sent"}` : ""}
        <ChevronDown className={`h-4 w-4 transition-transform ${campaignPanelOpen ? "rotate-180" : ""}`} aria-hidden="true" />
      </button>
      {campaignPanelOpen && <section id="companies-campaign-status" className="mt-2 rounded-xl border border-white/10 bg-white/[0.025] p-3 sm:p-4" aria-label="Campaign email status">
        <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-sm font-semibold text-white">Email campaign status</h2>
          <span role="status" className="text-xs text-slate-300">{campaignUsageQ.data ? `${campaignUsageQ.data.total.toLocaleString()} emails in this view` : "Loading full counts…"}</span>
        </div>
      <div className="flex flex-wrap items-center gap-2" aria-label="Campaign email status filter">
        {([
          ["all", "All emails", campaignUsageQ.data?.total],
          ["sent", "Sent", campaignUsageQ.data?.sent],
          ["unsent", "In campaign · not sent", campaignUsageQ.data?.unsent],
          ["available", "Not in any campaign", campaignUsageQ.data?.available],
        ] as const).map(([value, label]) => (
          <button
            key={value}
            type="button"
            onClick={() => { setCampaignView(value); setCampaignFocus(0); setSelected(new Set()); setBulkNotice(""); }}
            disabled={selectionBusy || (value !== "all" && !campaignUsageQ.data)}
            aria-pressed={campaignView === value}
            className={`min-h-11 rounded-lg border px-3 py-2 text-[12.5px] font-medium disabled:opacity-50 ${campaignView === value && !campaignFocus ? "border-teal-400/40 bg-teal-500/15 text-teal-100" : "border-white/10 text-slate-200 hover:bg-white/[0.06]"}`}
          >{label} {campaignUsageQ.data && <strong className="ml-1 tabular-nums">{(campaignUsageQ.data[value === "all" ? "total" : value] ?? 0).toLocaleString()}</strong>}</button>
        ))}
        {campaignUsageQ.isError && <span role="alert" className="text-xs text-rose-300">Campaign counts unavailable. <button type="button" className="underline" onClick={() => void campaignUsageQ.refetch()}>Retry</button></span>}
      </div>
      {campaignUsageQ.data && campaignUsageQ.data.campaigns.length > 0 && (
        <div className="mt-3 border-t border-white/10 pt-3">
          <p className="mb-2 text-xs font-medium text-slate-300">By campaign ({campaignUsageQ.data.campaigns.length}) · choose a count to see those emails</p>
          <div className="grid max-h-72 gap-2 overflow-y-auto pr-1 sm:grid-cols-2 xl:grid-cols-3">
            {campaignUsageQ.data.campaigns.map((item) => (
              <div key={item.id} className="flex min-w-0 items-center justify-between gap-2 rounded-lg border border-white/10 bg-white/[0.035] px-3 py-2">
                <span className="min-w-0 truncate text-xs font-medium text-slate-100" title={item.name}>{item.name}</span>
                <div className="flex shrink-0 gap-1">
                  <button type="button" disabled={selectionBusy || !item.unsent} onClick={() => { setCampaignView("unsent"); setCampaignFocus(item.id); setSelected(new Set()); }} className="min-h-10 rounded-md border border-sky-400/25 px-2 text-xs text-sky-200 disabled:opacity-40" aria-label={`${item.unsent} unsent emails in ${item.name}`} title="In campaign, not sent">{item.unsent} waiting</button>
                  <button type="button" disabled={selectionBusy || !item.sent} onClick={() => { setCampaignView("sent"); setCampaignFocus(item.id); setSelected(new Set()); }} className="min-h-10 rounded-md border border-emerald-400/25 px-2 text-xs text-emerald-200 disabled:opacity-40" aria-label={`${item.sent} sent emails in ${item.name}`} title="Sent from campaign">{item.sent} sent</button>
                </div>
              </div>
            ))}
          </div>
          {campaignFocus > 0 && <button type="button" onClick={() => setCampaignFocus(0)} className="mt-2 min-h-10 text-xs font-medium text-teal-200 underline">Clear campaign filter</button>}
        </div>
      )}
      </section>}
      <p className="directory-help">Select companies to organize or export them together. Your selection stays when you load more rows.</p>
          {junkNote && (
            <p className="mt-3 text-[12.5px] text-emerald-300 bg-emerald-500/10 rounded-lg px-3 py-2">
              {junkNote}
            </p>
          )}

      {/* Bulk organize bar — appears when rows are selected */}
      {selected.size > 0 && (
        <fieldset disabled={selectionBusy} aria-busy={selectionBusy} className="company-selection-toolbar min-w-0 mt-3 flex flex-wrap items-center gap-2 rounded-xl border border-indigo-500/20 bg-indigo-500/10 px-3 py-2.5">
          <span className="text-[12.5px] font-medium text-indigo-200">
            Bulk organize ({selected.size} selected)
          </span>
          <button type="button" disabled={selectionBusy} onClick={() => setSelected(new Set())} className="min-h-10 rounded-md px-2 text-xs text-slate-300 underline hover:text-white disabled:opacity-50">Clear selection</button>
          <Combobox
            className="w-40"
            value={bulkFolder}
            onChange={setBulkFolder}
            options={folderList.map((f) => f.name)}
            placeholder="Set folder…"
          />
          <input
            value={bulkTagsIn}
            onChange={(e) => setBulkTagsIn(e.target.value)}
            placeholder="Add tags (comma)…"
            className={`${selectCls} w-48`}
          />
          <button
            onClick={applyBulk}
            disabled={bulkBusy || (!bulkFolder.trim() && !bulkTagsIn.trim())}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-2 text-[12.5px] font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            {bulkBusy ? <Spinner className="h-3.5 w-3.5" /> : <Tag className="w-3.5 h-3.5" />}
            Apply
          </button>
          <button
            onClick={handleBulkDelete}
            disabled={selectionBusy}
            className="ml-auto inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-3 py-2 text-[12.5px] font-medium text-white hover:bg-rose-500 disabled:opacity-50"
          >
            {bulkDeleteBusy ? <Spinner className="h-3.5 w-3.5" /> : <Trash2 className="w-3.5 h-3.5" />}
            Delete selected ({selected.size})
          </button>
        </fieldset>
      )}
      {bulkNotice && <p role={bulkHasError ? "alert" : "status"} className={`mt-2 rounded-lg border px-3 py-2 text-[12.5px] ${bulkHasError ? "border-rose-400/30 bg-rose-500/10 text-rose-200" : "border-teal-400/20 bg-teal-500/10 text-teal-100"}`}>{bulkNotice}</p>}
      {bulkFailures.length > 0 && <details className="directory-alert"><summary>Review failed company updates</summary><ul>{bulkFailures.map(row => <li key={row.email}><strong>{row.email}</strong>: {row.message}</li>)}</ul></details>}

      {inGlobalSearch ? (
        <p className="directory-help text-[12.5px] text-indigo-300/90">
          {importId ? "File research collection" : date ? `Research date: ${fmtDate(date)}` : "Tag filter"}. This view includes matching companies across all folders.
        </p>
      ) : null}
      {folder === "*" ? (
        <p className="directory-help text-[12.5px] text-slate-400">
          All companies includes your inbox and every folder. Choose a collection above to narrow the view.
        </p>
      ) : null}



      {isError && (
        <p role="alert" className="directory-alert">
          Failed to load leads: {(error as Error).message}
          <button type="button" onClick={() => void refetch()} disabled={isFetching} className="ml-2 underline">Retry companies</button>
        </p>
      )}

      {isLoading ? (
        <div className="flex items-center gap-2 text-slate-500 text-sm py-16 justify-center">
          <Spinner /> Loading leads…
        </div>
      ) : isError && leads.length === 0 ? null : leads.length === 0 ? (
        <div className="directory-empty">
          <Search size={28} aria-hidden="true" />
          <h2>{anyFilterOn || q ? "No companies match these filters" : !folder && !inGlobalSearch ? "Your inbox is clear" : "No companies in this view"}</h2>
          {anyFilterOn || q ? (
            <>
              Adjust the filters{q ? " or search term" : ""} to see more companies.
              {anyFilterOn && <button type="button" onClick={clearFilters} className="directory-secondary-action">Clear filters</button>}
            </>
          ) : !folder && !inGlobalSearch ? (
            <>
              The inbox contains companies that have not been moved to a folder. Open{" "}
              <button
                onClick={() => navigate("/research")}
                className="text-indigo-400 hover:underline"
              >
                Research
              </button>{" "}
              to find new companies, or choose a collection above to review saved research.
            </>
          ) : folder === "*" ? (
            <>
              No company research has been saved yet. Open{" "}
              <button
                onClick={() => navigate("/research")}
                className="text-indigo-400 hover:underline"
              >
                Research
              </button>{" "}
              to find your first companies.
            </>
          ) : (
            <>
              Try a different collection, return to{" "}
              <button
                onClick={() => setFolder("")}
                className="text-indigo-400 hover:underline"
              >
                Unfiled
              </button>{" "}
              , or open{" "}
              <button
                onClick={() => navigate("/research")}
                className="text-indigo-400 hover:underline"
              >
                Research
              </button>{" "}
              to find more companies.
            </>
          )}
        </div>
      ) : (
        <>
        <div className="directory-results-heading">
          <div><h2>Company directory</h2><span>{visibleLeads.length.toLocaleString()} shown from {totalLeads.toLocaleString()} matching companies</span></div>
          <div className="company-density-control" role="group" aria-label="Company row spacing">
            <span>Row spacing</span>
            <div className="company-density-options">
              <button type="button" aria-pressed={rowDensity === "comfortable"} onClick={() => changeRowDensity("comfortable")}>Comfortable</button>
              <button type="button" aria-pressed={rowDensity === "compact"} onClick={() => changeRowDensity("compact")}>Compact</button>
            </div>
          </div>
        </div>
        <div className="company-table-scroll overflow-x-auto rounded-xl border border-white/5" data-density={rowDensity} tabIndex={0} role="region" aria-label="Company directory, scroll horizontally for all columns">
          <table className="company-table w-full text-[13.5px]">
            <thead>
              <tr className="bg-white/[0.02] text-left text-[12px] uppercase tracking-wide text-slate-500">
                <th className="px-4 py-3 font-medium w-10">
                  <button onClick={toggleSelectAll} disabled={selectionBusy || visibleLeads.length === 0} aria-label="Select all shown companies" aria-pressed={allVisibleSelected} className="flex min-h-11 min-w-11 items-center justify-center disabled:opacity-50">
                    {allVisibleSelected ? (
                      <CheckSquare className="w-4 h-4 text-indigo-400" />
                    ) : (
                      <Square className="w-4 h-4" />
                    )}
                  </button>
                </th>
                <th className="px-4 py-3 font-medium">Company</th>
                <th className="px-4 py-3 font-medium">Person</th>
                <th className="px-4 py-3 font-medium">LinkedIn</th>
                <th className="px-4 py-3 font-medium">Labels</th>
                <th className="px-4 py-3 font-medium">Stage</th>
                <th className="px-4 py-3 font-medium">Extracted</th>
                <th className="px-4 py-3 font-medium">Score</th>
                <th className="px-4 py-3 font-medium">Recommendation</th>
                <th className="px-4 py-3 font-medium">Reason</th>
                <th className="px-4 py-3 font-medium w-20"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {visibleLeads.map((l) => {
                const expanded = expandedEmail === l.email;
                const isChecked = selected.has(l.email);
                const isVisited = visited.has(l.email);
                const isLast = lastOpened === l.email;
                return (
                  <tr
                    key={l.email}
                    data-selected={isChecked}
                    onClick={() => {
                      markVisited(l.email);
                      saveLeadsScroll(location);
                      // Carry the list's OWN url (filters included) so the detail
                      // screen's back link returns to this folder/tag/date view
                      // instead of the bare Inbox.
                      navigate(`/leads/${encodeURIComponent(l.email)}`, {
                        state: { from: location.pathname + location.search, listLocationKey: location.key },
                      });
                    }}
                    /* Visited rows get a real marker (tint + ✓ badge), not just
                       dimming — a faded row reads as broken data instead of
                       "already seen". The LAST opened row also gets an indigo
                       left accent: "you were here" when you come back. */
                    className={`cursor-pointer align-top border-t border-white/5 hover:bg-white/[0.03] ${
                      isChecked
                        ? "bg-indigo-500/[0.06]"
                        : isLast
                          ? "bg-indigo-500/[0.09]"
                          : isVisited
                            ? "bg-emerald-500/[0.05]"
                            : ""
                    }`}
                  >
                    <td className="px-4 py-3">
                      <button
                        aria-label={`Select ${l.company || l.email}`}
                        disabled={selectionBusy}
                        aria-pressed={isChecked}
                        onClick={(e) => {
                          e.stopPropagation();
                          toggleSelect(l.email);
                        }}
                        className="flex min-h-11 min-w-11 items-center justify-center"
                      >
                        {isChecked ? (
                          <CheckSquare className="w-4 h-4 text-indigo-400" />
                        ) : (
                          <Square className="w-4 h-4 text-slate-500" />
                        )}
                      </button>
                    </td>
                    <td
                      className={`px-4 py-3 max-w-[240px] border-l-2 ${
                        isLast ? "border-indigo-400" : "border-transparent"
                      }`}
                    >
                      <div className="company-identity"><span className="company-monogram" aria-hidden="true">{(l.company || l.email).slice(0, 2).toUpperCase()}</span><div className="min-w-0">
                      <div className="flex items-center gap-1.5 font-medium text-white">
                        {isLast ? (
                          <span
                            className="inline-flex min-h-5 shrink-0 items-center rounded bg-indigo-500/30 px-1.5 text-[12px] font-semibold text-indigo-200"
                            title="Last company you opened"
                          >
                            Last opened
                          </span>
                        ) : (
                          isVisited && (
                            <span
                              className="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-emerald-500/25 text-[12px] text-emerald-300"
                              title="Research previously viewed"
                            >
                              ✓
                            </span>
                          )
                        )}
                        <Link to={`/leads/${encodeURIComponent(l.email)}`} state={{ from: location.pathname + location.search, listLocationKey: location.key }} onClick={(event) => { event.stopPropagation(); markVisited(l.email); saveLeadsScroll(location); }} className="company-open truncate text-left" title={l.company || l.email}>{l.company || "Company not named"}</Link>
                      </div>
                      <div className="truncate text-[12px] text-slate-400">{l.email}</div>
                      {emailedEmails.has(l.email.toLowerCase()) ? <span className="mt-1 inline-flex max-w-full truncate rounded-md border border-emerald-400/30 bg-emerald-500/10 px-1.5 py-0.5 text-[12px] text-emerald-200" title={campaignDetails[l.email.toLowerCase()]?.campaign_name}>Sent · {campaignDetails[l.email.toLowerCase()]?.campaign_name}</span> : queuedEmails.has(l.email.toLowerCase()) ? <span className="mt-1 inline-flex max-w-full truncate rounded-md border border-sky-400/30 bg-sky-500/10 px-1.5 py-0.5 text-[12px] text-sky-200" title={campaignDetails[l.email.toLowerCase()]?.campaign_name}>Not sent · {campaignDetails[l.email.toLowerCase()]?.campaign_name}</span> : null}
                      {l.source && (
                        <span className="mt-1 inline-flex max-w-full items-center truncate rounded-md border border-indigo-500/20 bg-indigo-500/10 px-1.5 py-0.5 text-[12px] text-indigo-300">
                          <Search size={11} aria-hidden="true" className="mr-1 shrink-0" /> {l.source}
                        </span>
                      )}
                      </div></div>
                    </td>
                    <td className="px-4 py-3">
                      <div className="text-slate-200">{l.person || "—"}</div>
                      <div className="text-[12px] text-slate-400">{l.role || "role unknown"}</div>
                    </td>
                    <td className="px-4 py-3 max-w-[150px]">
                      {l.linkedin ? (
                        <a
                          href={/^https?:\/\//i.test(l.linkedin) ? l.linkedin : `https://${l.linkedin}`}
                          target="_blank"
                          rel="noreferrer"
                          onClick={(e) => e.stopPropagation()}
                          title={l.linkedin}
                          /* truncate, NOT break-all: a long /in/ URL used to wrap
                             one word-fragment per line and stretch the row. */
                          className="block truncate text-[12px] text-indigo-400 hover:underline"
                        >
                          {l.linkedin}
                        </a>
                      ) : null}
                    </td>
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap gap-1 max-w-[200px]">
                        {l.folder && (
                          <button
                            onClick={(ev) => {
                              ev.stopPropagation();
                              setFolder(l.folder);
                            }}
                            title={`${l.folder} folder me is type ka data dekhein`}
                            className="inline-flex items-center rounded-md border border-amber-400/30 bg-amber-500/10 px-1.5 py-0.5 text-[12px] text-amber-300 hover:bg-amber-500/20"
                          >
                            <FolderOpen size={11} aria-hidden="true" className="mr-1" /> {l.folder}
                          </button>
                        )}
                        {l.tags.slice(0, 3).map((t) => (
                          <span
                            key={t}
                            className="inline-flex items-center rounded-md border border-indigo-500/25 bg-indigo-500/10 px-1.5 py-0.5 text-[12px] text-indigo-300"
                          >
                            {t}
                          </span>
                        ))}
                        {l.tags.length > 3 && (
                          <span className="inline-flex items-center rounded-md border border-white/10 px-1.5 py-0.5 text-[12px] text-slate-500">
                            +{l.tags.length - 3}
                          </span>
                        )}
                        {!l.folder && l.tags.length === 0 && (
                          <span className="text-[12px] text-slate-600">—</span>
                        )}
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      {/* The lead's CRM stage — clicking the chip filters the
                          list to that stage (second click clears it). */}
                      <button
                        onClick={(ev) => {
                          ev.stopPropagation();
                          setStage(stage === l.crm_status ? "" : l.crm_status);
                        }}
                        title={`Stage: ${crmStageLabel(l.crm_status)} — click to filter`}
                        className={`inline-flex items-center rounded-full px-2 py-0.5 text-[12px] font-medium ${crmStageBadge(l.crm_status)} ${
                          stage === l.crm_status ? "ring-1 ring-white/40" : ""
                        }`}
                      >
                        {crmStageLabel(l.crm_status)}
                      </button>
                      {l.next_action && (
                        <div className="mt-1 max-w-[130px] truncate text-[12px] text-slate-500" title={l.next_action}>
                          → {l.next_action}
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-3">
                      {l.created_at ? (
                        <span className="inline-flex items-center rounded-md border border-white/10 px-1.5 py-0.5 text-[12px] text-slate-400 whitespace-nowrap">
                          {fmtDate(l.created_at)}
                        </span>
                      ) : (
                        <span className="text-[12px] text-slate-600">—</span>
                      )}
                    </td>
                    <td className="px-4 py-3">
                      <div className={`font-semibold ${scoreColor(l.score)}`}>{l.score.toFixed(1)}</div>
                      {/* Quality bar — the number gets a proportional visual so
                          strong rows pop while scanning, weak ones don't. */}
                      <div className="mt-1.5 h-1 w-12 rounded-full bg-white/[0.06] overflow-hidden">
                        <div
                          className={`h-full rounded-full ${
                            l.score >= 7 ? "bg-emerald-300" : l.score >= 4 ? "bg-amber-300" : "bg-slate-400"
                          }`}
                          style={{ width: `${Math.min(100, Math.max(0, l.score * 10))}%` }}
                        />
                      </div>
                    </td>
                    <td className="px-4 py-3">
                      <Badge value={l.recommendation} />
                    </td>
                    <td className="px-4 py-3 text-slate-300 w-[280px] max-w-[280px]">
                      {/* Collapsed by default: ONE line, so every row is the
                          same height and the table stays scannable. The full
                          reason + proof links open on click — the reason used to
                          render in full and blow rows up to ~500px. */}
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          setExpandedEmail(expanded ? null : l.email);
                        }}
                        className="w-full text-left"
                        title={expanded ? "Hide research" : l.reason || ""}
                        aria-expanded={expanded}
                      >
                        {!expanded && (
                          <span className="block text-[12.5px] line-clamp-1">
                            {l.reason || "—"}
                          </span>
                        )}
                        {l.reason && (
                          <span className="mt-0.5 inline-block text-[12px] text-indigo-400 hover:underline">
                            {expanded ? "Hide research" : "Review research"}
                          </span>
                        )}
                      </button>
                      {expanded && (
                        <div className="mt-2 border-t border-white/5 pt-2">
                          <p className="text-[12.5px] text-slate-200">{l.reason || "—"}</p>
                          <div className="mt-2 border-t border-white/5 pt-2">
                            {detailQ.isLoading ? (
                              <Spinner className="h-3 w-3" />
                            ) : (
                              <ProofLinks
                                evidence={detailQ.data?.intent?.evidence ?? []}
                                fallback={detailQ.data?.intent?.reason ?? l.reason}
                              />
                            )}
                          </div>
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right whitespace-nowrap">
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          startEdit(l.email);
                        }}
                        aria-label={`Organize ${l.email}`}
                        disabled={selectionBusy}
                        title="Set folder / tags"
                        className="inline-flex items-center justify-center rounded-lg border border-white/5 p-1.5 text-slate-500 hover:text-amber-300 hover:border-amber-400/30"
                      >
                        <Tag className="w-4 h-4" />
                      </button>
                      <button
                        onClick={(e) => {
                          e.stopPropagation();
                          handleDelete(l.email);
                        }}
                        disabled={selectionBusy || busyEmail === l.email}
                        aria-label={`Delete ${l.email}`}
                        title="Delete (data management)"
                        className="ml-1 inline-flex items-center justify-center rounded-lg border border-white/5 p-1.5 text-slate-500 hover:text-rose-300 hover:border-rose-400/30 disabled:opacity-50"
                      >
                        {busyEmail === l.email ? (
                          <Spinner className="h-4 w-4" />
                        ) : (
                          <Trash2 className="w-4 h-4" />
                        )}
                      </button>
                    </td>
                  </tr>
                );
              })}
              {visibleLeads.length === 0 && (
                <tr><td colSpan={11} className="px-4 py-8 text-center text-[13px] text-slate-300">
                  No emails in this group among loaded rows. {pageQ.hasNextPage ? "Use Show more to check the next page." : "Try another group."}
                </td></tr>
              )}
            </tbody>
          </table>
        </div>

        {/* Show more — the backend pages in SQL (limit 100), so only one page is
            downloaded at a time (the root cause of the slow screen was the whole
            store + 4 full scans). Revealed only while another page exists. */}
        {pageQ.hasNextPage && (
          <div className="mt-4 flex justify-center">
            <button
              onClick={() => pageQ.fetchNextPage()}
              disabled={pageQ.isFetchingNextPage}
              className="inline-flex items-center gap-2 rounded-lg border border-white/5 bg-white/[0.02] px-5 py-2.5 text-[13px] text-slate-200 hover:bg-white/[0.06] disabled:opacity-60"
            >
              {pageQ.isFetchingNextPage ? <Spinner className="h-4 w-4" /> : <ArrowDown size={15} />}
              Show more ({leads.length} / {totalLeads})
            </button>
          </div>
        )}
        </>
      )}

      </section>
      </div>

      {/* Organize one lead — modal editor */}
      {editEmail && (
        <DialogSurface
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-6"
          onClose={() => setEditEmail(null)}
          labelledBy="organize-company-title"
        >
          <div
            className="w-full max-w-md rounded-2xl border border-white/10 bg-[#11151E] p-5 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h2 id="organize-company-title" className="text-[15px] font-semibold text-white">Organize company</h2>
              <button type="button" aria-label="Close organization dialog" onClick={() => setEditEmail(null)} className="text-slate-500 hover:text-slate-200">
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="mt-1 text-[12.5px] text-slate-500 break-all">{editEmail}</p>
            <label className={`${labelCls} block mt-4 mb-1`}>Folder</label>
            <Combobox
              value={editFolder}
              onChange={setEditFolder}
              options={folderList.map((f) => f.name)}
              placeholder="e.g. Hot, Texas, No folder…"
            />
            <label className={`${labelCls} block mt-3 mb-1`}>Tags (comma separated)</label>
            <input
              value={editTags}
              onChange={(e) => setEditTags(e.target.value)}
              placeholder="Hot, Texas, Follow-up"
              className={selectCls}
            />
            {editError && <p role="alert" className="directory-alert">{editError}</p>}
            <div className="mt-5 flex justify-end gap-2">
              <button
                onClick={() => setEditEmail(null)}
                className="rounded-lg border border-white/5 px-4 py-2 text-[13px] text-slate-300 hover:bg-white/[0.04]"
              >
                Cancel
              </button>
              <button
                onClick={saveEdit}
                disabled={organize.isPending}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-[13px] font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                {organize.isPending ? <Spinner className="h-3.5 w-3.5" /> : <Tag className="w-3.5 h-3.5" />}
                Save
              </button>
            </div>
          </div>
        </DialogSurface>
      )}

      {/* Mandatory structured reason before any delete (single or bulk) —
          the AI learning gate. count=selected.size for the bulk marker "*". */}
      <DeleteReasonDialog
        count={pendingDelete === "*" ? selected.size : pendingDelete ? 1 : 0}
        busy={del.isPending || bulkDeleteBusy}
        onClose={() => setPendingDelete(null)}
        onConfirm={confirmDelete}
        error={deleteError}
      />
    </div>
  );
}

function ProofLinks({
  evidence,
  fallback,
}: {
  evidence: EvidenceFact[];
  fallback?: string;
}) {
  const links = evidence.filter((e) => e.source_url);
  if (links.length === 0) {
    return (
      <p className="text-[12px] text-slate-600">
        {fallback ? "No source link recorded." : "No proof links."}
      </p>
    );
  }
  // Dedupe by URL: many facts from the same page (e.g. one LinkedIn profile)
  // show the link ONCE with their claims stacked beneath, so the proof block
  // doesn't repeat the same URL for every fact.
  const byUrl = new Map<string, string[]>();
  for (const e of links) {
    if (!byUrl.has(e.source_url)) byUrl.set(e.source_url, []);
    byUrl.get(e.source_url)!.push(e.claim);
  }
  return (
    <ul className="flex flex-col gap-1.5">
      {Array.from(byUrl.entries()).map(([url, claims], i) => (
        <li key={i}>
          <a
            href={url}
            target="_blank"
            rel="noreferrer"
            onClick={(ev) => ev.stopPropagation()}
            className="text-[12px] text-indigo-400 hover:underline break-all"
          >
            {url}
          </a>
          {claims.filter(Boolean).map((c, j) => (
            <p key={j} className="text-[12px] text-slate-500 mt-0.5">{c}</p>
          ))}
        </li>
      ))}
    </ul>
  );
}

function Badge({ value }: { value: string }) {
  const b = recommendationBadge(value);
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[12px] ${b.cls}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${b.dot}`} />
      {recommendationLabel(value)}
    </span>
  );
}

/** Blob-download CSV text the server already rendered (honours the server's
 * exact filters + BOM). The client no longer re-derives rows locally. */
function downloadCsvText(text: string, filename: string) {
  const blob = new Blob([text], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function Filter({ children }: { children: React.ReactNode }) {
  return <div className="flex flex-col gap-1">{children}</div>;
}

function pctOf(n: number, total: number): string {
  if (!total) return "0%";
  return `${Math.round((n / total) * 100)}%`;
}

/** Mini stat card for the Leads stat strip — same visual language as the
 *  Dashboard cards (border/white-2% surface, icon chip, big value), but
 *  compact. Clickable cards toggle the matching filter. */
function StatMini({
  label,
  value,
  sub,
  icon: Icon,
  tint = "slate",
  active = false,
  onClick,
}: {
  label: string;
  value: string;
  sub: string;
  icon: typeof Layers;
  tint?: "emerald" | "amber" | "indigo" | "slate";
  active?: boolean;
  onClick?: () => void;
}) {
  const tintCls =
    tint === "emerald"
      ? "bg-emerald-500/15 text-emerald-300"
      : tint === "amber"
        ? "bg-amber-500/15 text-amber-300"
        : tint === "indigo"
          ? "bg-indigo-500/15 text-indigo-400"
          : "bg-slate-500/15 text-slate-400";
  const cls = `company-stat rounded-xl border p-4 text-left transition-colors ${
    onClick ? "cursor-pointer hover:bg-white/[0.04]" : ""
  } ${active ? "border-indigo-500/50 bg-indigo-500/[0.08]" : "border-white/5 bg-white/[0.02]"}`;
  const body = (
    <>
      <div className="flex items-center justify-between gap-2">
        <span className="text-[12.5px] text-slate-400">{label}</span>
        <div className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ${tintCls}`}>
          <Icon className="h-[15px] w-[15px]" strokeWidth={1.9} />
        </div>
      </div>
      <div className="mt-1.5 text-[22px] font-semibold text-white">{value}</div>
      <div className="mt-0.5 text-[12px] text-slate-500">{sub}</div>
    </>
  );
  return onClick ? (
    <button type="button" onClick={onClick} aria-pressed={active} className={cls}>
      {body}
    </button>
  ) : (
    <div className={cls}>{body}</div>
  );
}

function PlaceChip({
  active,
  icon,
  onClick,
  title,
  children,
}: {
  active: boolean;
  icon: React.ReactNode;
  onClick: () => void;
  title?: string;
  children: React.ReactNode;
}) {
  return (
    <button
      onClick={onClick}
      title={title}
      aria-pressed={active}
      className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-[12.5px] transition-colors ${
        active
          ? "border-indigo-500/50 bg-indigo-500/20 text-indigo-100"
          : "border-white/5 bg-white/[0.03] text-slate-300 hover:bg-white/[0.06] hover:text-slate-100"
      }`}
    >
      <span className={active ? "text-indigo-200" : "text-slate-400"}>{icon}</span>
      {children}
    </button>
  );
}

/** "YYYY-MM-DD" -> "Sep 1, 2026" (built from parts to avoid UTC shifts). */
function fmtDate(iso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || "");
  if (!m) return iso;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

const selectCls =
  "bg-white/[0.04] border border-white/5 rounded-lg px-3 py-2 text-[13px] text-slate-300 outline-none focus:ring-2 focus:ring-indigo-500/40";

const labelCls = "text-[12px] font-medium text-slate-500 uppercase tracking-wide";
