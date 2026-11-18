import "../styles/outreach.css";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import {
  Send,
  Pause,
  Play,
  Trash2,
  Plus,
  X,
  CheckCircle2,
  AlertTriangle,
  Info,
  Eye,
  Pencil,
  ShieldCheck,
  Wand2,
  Mail,
  Clock,
  Search,
  CheckCheck,
  Layers,
  Filter,
  RotateCcw,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import { PageHeader } from "../components/PageHeader";
import { SenderIdentity } from "../components/SenderIdentity";
import { SendingPolicyNotice, useSendingPolicy } from "../components/SendingPolicyStatus";
import { canSendCampaign, canSendFromAccount } from "../lib/emailAccountCapabilities";
import type {
  Campaign,
  CampaignSend,
  CampaignUpdateInput,
  EmailAccount,
  SpamFinding,
} from "../types";
import type { FollowupInput } from "../types";

/** Template variables — the ONLY facts that can appear in an email (all from
 * the lead's researched dossier; unknown/empty render blank, never
 * invented). */
const TEMPLATE_VARS = [
  "{{first_name}}",
  "{{last_name}}",
  "{{person_name}}",
  "{{role}}",
  "{{company_name}}",
  "{{location}}",
  "{{domain}}",
];

const LIFECYCLE_FILTERS = [
  { key: "all", label: "All campaigns", hint: "Every outreach run", icon: Layers },
  { key: "scheduled", label: "Scheduled", hint: "Waiting for the start time", icon: Clock },
  { key: "initial_sending", label: "Initial emails", hint: "First introductions", icon: Mail },
  { key: "waiting_followup", label: "Follow-ups", hint: "Waiting or in progress", icon: Send },
  { key: "paused", label: "Paused", hint: "Review before continuing", icon: Pause },
  { key: "completed", label: "Completed", hint: "Outreach finished", icon: CheckCheck },
] as const;

const PAUSE_REASONS: Record<string, string> = {
  user: "Paused by you",
  rate_limited: "Sending account rate limited — resumes after cooldown",
  account: "Sending account disconnected — resumes when reconnected",
  deliverability: "Paused after 3 consecutive delivery failures",
};

export interface CampaignStageInfo {
  key: "completed" | "initial_sending" | "waiting_followup" | "followup_sending" | "paused" | "scheduled";
  label: string;
  badgeCls: string;
  dotCls: string;
  description: string;
  step0Sent: number;
  step0Pending: number;
  step0Failed: number;
  step0Total: number;
  step0Pct: number;
  step0Done: boolean;
  hasFollowups: boolean;
  followupCount: number;
  followupSent: number;
  followupPending: number;
  followupFailed: number;
  followupTotal: number;
  followupPct: number;
  followupDone: boolean;
  nextFollowupAt: string;
}

export function getCampaignStage(c: Campaign, sendingPausedGlobally = false): CampaignStageInfo {
  const step0Sent = c.step0_sent ?? c.sent;
  const step0Pending = c.step0_pending ?? c.pending;
  const step0Failed = c.step0_failed ?? c.failed;
  const step0Total = c.step0_total ?? (step0Sent + step0Pending + step0Failed);
  const step0Pct = step0Total > 0 ? Math.min(100, Math.round((step0Sent / step0Total) * 100)) : 0;
  const step0Done = step0Pending === 0 && (step0Sent > 0 || c.status === "completed");

  const followupCount = c.followup_count ?? 0;
  const hasFollowups = followupCount > 0;
  const followupSent = c.followup_sent ?? 0;
  const followupPending = c.followup_pending ?? 0;
  const followupFailed = c.followup_failed ?? 0;
  const followupTotal = followupSent + followupPending + followupFailed;
  const followupPct = followupTotal > 0 ? Math.min(100, Math.round((followupSent / followupTotal) * 100)) : 0;
  const followupDone = !hasFollowups || (step0Done && followupPending === 0 && (followupSent > 0 || c.status === "completed"));
  const nextFollowupAt = c.next_followup_at || "";

  if (sendingPausedGlobally && (c.status === "running" || c.status === "scheduled")) {
    return {
      key: "paused",
      label: "Paused globally",
      badgeCls: "bg-amber-500/15 text-amber-300 border-amber-500/30",
      dotCls: "bg-amber-400",
      description: "Admin paused campaign sending system-wide",
      step0Sent, step0Pending, step0Failed, step0Total, step0Pct, step0Done,
      hasFollowups, followupCount, followupSent, followupPending, followupFailed, followupTotal, followupPct, followupDone, nextFollowupAt,
    };
  }

  if (c.status === "paused") {
    const reasonText = PAUSE_REASONS[c.paused_reason] || "Paused";
    return {
      key: "paused",
      label: reasonText,
      badgeCls: "bg-amber-500/15 text-amber-300 border-amber-500/30",
      dotCls: "bg-amber-400",
      description: reasonText,
      step0Sent, step0Pending, step0Failed, step0Total, step0Pct, step0Done,
      hasFollowups, followupCount, followupSent, followupPending, followupFailed, followupTotal, followupPct, followupDone, nextFollowupAt,
    };
  }

  if (c.status === "scheduled") {
    return {
      key: "scheduled",
      label: "Scheduled",
      badgeCls: "bg-sky-500/15 text-sky-300 border-sky-500/30",
      dotCls: "bg-sky-400",
      description: `Starts ${fmtLocal(c.start_at)}`,
      step0Sent, step0Pending, step0Failed, step0Total, step0Pct, step0Done,
      hasFollowups, followupCount, followupSent, followupPending, followupFailed, followupTotal, followupPct, followupDone, nextFollowupAt,
    };
  }

  if (c.status === "completed" || (step0Done && (!hasFollowups || followupDone))) {
    const desc = hasFollowups
      ? "Initial and follow-up processing finished; review delivery records"
      : "Initial email processing finished; review delivery records";
    return {
      key: "completed",
      label: "Completed",
      badgeCls: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
      dotCls: "bg-emerald-400",
      description: desc,
      step0Sent, step0Pending, step0Failed, step0Total, step0Pct, step0Done: true,
      hasFollowups, followupCount, followupSent, followupPending, followupFailed, followupTotal, followupPct, followupDone: true, nextFollowupAt,
    };
  }

  if (step0Pending > 0) {
    return {
      key: "initial_sending",
      label: "1st Email In Progress",
      badgeCls: "bg-indigo-500/15 text-indigo-300 border-indigo-500/30",
      dotCls: "bg-indigo-400 animate-pulse",
      description: `Sending 1st email: ${step0Sent} of ${step0Total} sent (${step0Pending} remaining)`,
      step0Sent, step0Pending, step0Failed, step0Total, step0Pct, step0Done: false,
      hasFollowups, followupCount, followupSent, followupPending, followupFailed, followupTotal, followupPct, followupDone: false, nextFollowupAt,
    };
  }

  if (step0Done && hasFollowups && followupPending > 0) {
    const isPast = nextFollowupAt && new Date(nextFollowupAt).getTime() <= Date.now();
    if (isPast) {
      return {
        key: "followup_sending",
        label: "Follow-up In Progress",
        badgeCls: "bg-purple-500/15 text-purple-300 border-purple-500/30",
        dotCls: "bg-purple-400 animate-pulse",
        description: `1st email done. Sending follow-ups: ${followupSent} sent (${followupPending} remaining)`,
        step0Sent, step0Pending, step0Failed, step0Total, step0Pct, step0Done: true,
        hasFollowups, followupCount, followupSent, followupPending, followupFailed, followupTotal, followupPct, followupDone: false, nextFollowupAt,
      };
    }
    return {
      key: "waiting_followup",
      label: "Waiting for follow-up",
      badgeCls: "bg-amber-400/15 text-amber-200 border-amber-400/30",
      dotCls: "bg-amber-400",
      description: `Initial processing finished (${step0Sent} sent). Follow-up scheduled: ${nextFollowupAt ? fmtLocal(nextFollowupAt) : "pending delay timer"}`,
      step0Sent, step0Pending, step0Failed, step0Total, step0Pct, step0Done: true,
      hasFollowups, followupCount, followupSent, followupPending, followupFailed, followupTotal, followupPct, followupDone: false, nextFollowupAt,
    };
  }

  return {
    key: "initial_sending",
    label: c.status || "Active",
    badgeCls: "bg-slate-500/15 text-slate-300 border-slate-500/30",
    dotCls: "bg-slate-400",
    description: "",
    step0Sent, step0Pending, step0Failed, step0Total, step0Pct, step0Done,
    hasFollowups, followupCount, followupSent, followupPending, followupFailed, followupTotal, followupPct, followupDone, nextFollowupAt,
  };
}

const INPUT =
  "w-full bg-surface border border-line rounded-lg px-3.5 py-2.5 text-[13px] text-white placeholder:text-slate-400 outline-none focus:ring-2 focus:ring-indigo-500/50 focus:border-indigo-400";

/** One send row's status chip. */
function sendStatus(s: CampaignSend): { label: string; cls: string } {
  if (s.replied_at)
    return { label: "Replied", cls: "bg-amber-500/15 text-amber-300" };
  if (s.state === "sent")
    return { label: "Sent", cls: "bg-emerald-500/15 text-emerald-300" };
  if (s.state === "pending")
    return { label: "Queued", cls: "bg-sky-500/15 text-sky-300" };
  if (s.state === "failed")
    return { label: "Failed", cls: "bg-rose-500/15 text-rose-300" };
  return {
    label: s.error === "lead replied" ? "Stopped (replied)" : "Cancelled",
    cls: "bg-slate-500/15 text-slate-400",
  };
}

function fmtLocal(iso: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

/** Suggest a nearby start on the user's own clock, without fixing it at 9 AM. */
function defaultStart(): string {
  const d = new Date(Date.now() + 10 * 60_000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function localDateTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function isIntegerWithin(value: number, min: number, max: number): boolean {
  return Number.isInteger(value) && value >= min && value <= max;
}

function DelayFields({ min, max, setMin, setMax }: {
  min: number; max: number; setMin: (n: number) => void; setMax: (n: number) => void;
}) {
  return <div className="mt-3">
    <p className="text-[12px] text-slate-400">Delay between emails (seconds)</p>
    <div className="mt-1 grid grid-cols-2 gap-3">
      <label className="text-[11.5px] text-slate-500">Minimum
        <input type="number" min={20} max={3600} className={`${INPUT} mt-1`} value={min} onChange={(e) => setMin(Number(e.target.value))} />
      </label>
      <label className="text-[11.5px] text-slate-500">Maximum
        <input type="number" min={20} max={7200} className={`${INPUT} mt-1`} value={max} onChange={(e) => setMax(Number(e.target.value))} />
      </label>
    </div>
    <p className="mt-1.5 text-[11.5px] text-slate-500">Minimum 20 seconds after the previous email finishes sending. Set both fields equal for a fixed gap.</p>
    {(!isIntegerWithin(min, 20, 3600) || !isIntegerWithin(max, 20, 7200) || max < min) && <p className="mt-1 text-[11.5px] text-rose-400">Use whole seconds within the allowed range, with maximum no shorter than minimum.</p>}
  </div>;
}

export default function Campaigns() {
  const [building, setBuilding] = useState(false);
  const [banner, setBanner] = useState<{ ok: boolean; text: string } | null>(null);
  const [filterStage, setFilterStage] = useState<"all" | "scheduled" | "initial_sending" | "waiting_followup" | "completed" | "paused">("all");
  const [searchQuery, setSearchQuery] = useState("");
  const queryClient = useQueryClient();
  const [params] = useSearchParams();
  const openNew = params.get("new") === "1";
  useEffect(() => {
    if (openNew) setBuilding(true);
  }, [openNew]);

  // Live-ish list: progress advances while the scheduler drains.
  const campaigns = useQuery({
    queryKey: ["campaigns"],
    queryFn: () => api.campaigns(),
    refetchInterval: 15000,
  });
  const sendingPolicy = useSendingPolicy();

  // Retain account capabilities as well as addresses for existing operations.
  const accounts = useQuery({
    queryKey: ["email-accounts"],
    queryFn: () => api.emailAccounts(),
  });
  const accountsById = Object.fromEntries((accounts.data || []).map((account) => [account.id, account.email])) as Record<number, string>;
  const campaignCanSend = (campaign: Campaign) => campaigns.isSuccess && sendingPolicy.allowed && accounts.isSuccess && canSendCampaign(campaign, accounts.data);
  const requireCampaignSending = (id: number) => {
    const campaign = campaigns.data?.find((item) => item.id === id);
    if (!campaign || !campaignCanSend(campaign)) throw new Error("Confirm sending availability and reconnect a sending-capable account before continuing this campaign.");
  };

  const pause = useMutation({
    mutationFn: (id: number) => api.pauseCampaign(id),
    onSuccess: () => { setBanner({ ok: true, text: "Campaign paused." }); queryClient.invalidateQueries({ queryKey: ["campaigns"] }); },
    onError: (error: Error) => setBanner({ ok: false, text: error.message }),
  });
  const resume = useMutation({
    mutationFn: (id: number) => { requireCampaignSending(id); return api.resumeCampaign(id); },
    onSuccess: () => { setBanner({ ok: true, text: "Campaign resumed." }); queryClient.invalidateQueries({ queryKey: ["campaigns"] }); },
    onError: (error: Error) => setBanner({ ok: false, text: error.message }),
  });
  const continueNow = useMutation({
    mutationFn: (id: number) => { requireCampaignSending(id); return api.continueCampaignNow(id); },
    onSuccess: (result) => {
      setBanner({ ok: true, text: result.message });
      queryClient.invalidateQueries({ queryKey: ["campaigns"] });
    },
    onError: (error: Error) => setBanner({ ok: false, text: error.message }),
  });
  const remove = useMutation({
    mutationFn: (id: number) => api.deleteCampaign(id),
    onSuccess: () => {
      setBanner({ ok: true, text: "Campaign deleted." });
      queryClient.invalidateQueries({ queryKey: ["campaigns"] });
    },
    onError: (error: Error) => setBanner({ ok: false, text: error.message }),
  });

  const retryAll = useMutation({
    mutationFn: () => {
      const failed = campaigns.data?.filter((campaign) => campaign.failed > 0);
      if (!campaigns.isSuccess || !failed?.length || !failed.every(campaignCanSend)) throw new Error("Confirm sending availability and a usable sender for every failed campaign, or retry eligible campaigns individually.");
      return api.retryAllFailedCampaigns();
    },
    onSuccess: (result) => {
      setBanner({ ok: true, text: `Successfully re-queued ${result.retried} failed email(s) across all campaigns back to pending.` });
      queryClient.invalidateQueries({ queryKey: ["campaigns"] });
    },
    onError: (error: Error) => setBanner({ ok: false, text: error.message }),
  });

  const campaignList = campaigns.data || [];
  const totalFailed = campaignList.reduce((acc, c) => acc + (c.failed || 0), 0);
  const unavailableFailedCampaigns = accounts.isSuccess ? campaignList.filter((campaign) => campaign.failed > 0 && !canSendCampaign(campaign, accounts.data)) : [];
  const unavailableActiveCampaigns = accounts.isSuccess ? campaignList.filter((campaign) => campaign.status !== "completed" && !canSendCampaign(campaign, accounts.data)) : [];
  const canRetryAll = campaigns.isSuccess && totalFailed > 0 && sendingPolicy.allowed && accounts.isSuccess && unavailableFailedCampaigns.length === 0;
  const campaignsWithStage = campaignList.map((c) => ({
    campaign: c,
    stage: getCampaignStage(c, sendingPolicy.paused),
  }));

  const countsByStage = {
    all: campaignsWithStage.length,
    scheduled: campaignsWithStage.filter((i) => i.stage.key === "scheduled").length,
    initial_sending: campaignsWithStage.filter((i) => i.stage.key === "initial_sending").length,
    waiting_followup: campaignsWithStage.filter(
      (i) => i.stage.key === "waiting_followup" || i.stage.key === "followup_sending"
    ).length,
    completed: campaignsWithStage.filter((i) => i.stage.key === "completed").length,
    paused: campaignsWithStage.filter((i) => i.stage.key === "paused").length,
  };

  const filteredCampaigns = campaignsWithStage.filter(({ campaign: c, stage }) => {
    if (filterStage === "scheduled" && stage.key !== "scheduled") return false;
    if (filterStage === "initial_sending" && stage.key !== "initial_sending") return false;
    if (
      filterStage === "waiting_followup" &&
      stage.key !== "waiting_followup" &&
      stage.key !== "followup_sending"
    )
      return false;
    if (filterStage === "completed" && stage.key !== "completed") return false;
    if (filterStage === "paused" && stage.key !== "paused") return false;

    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase().trim();
      const matchName = c.name.toLowerCase().includes(q);
      const matchEmail =
        (c.account_email || "").toLowerCase().includes(q) ||
        (c.account_emails || []).some((e) => e.toLowerCase().includes(q));
      const matchSubject = (c.subject || "").toLowerCase().includes(q);
      if (!matchName && !matchEmail && !matchSubject) return false;
    }
    return true;
  });

  return (
    <div className="workspace-page outreach-workspace campaigns-page">
      <div className="outreach-page-header">
        <PageHeader
          title="Campaign desk"
          subtitle="Build the introduction. Plan the follow-up. Keep each conversation moving."
        />
        <button type="button" onClick={() => setBuilding(true)} aria-expanded={building}
          className="primary-action"><Plus size={17} /> New campaign</button>
      </div>

      <SendingPolicyNotice policy={sendingPolicy} />
      {accounts.isPending && <p role="status" className="mt-3 text-[13px] text-slate-400">Checking campaign sending accounts…</p>}
      {accounts.isError && <p role="alert" className="mt-3 text-[13px] text-rose-300">Campaign sending accounts could not be checked. <button type="button" className="min-h-11 underline" onClick={() => void accounts.refetch()}>Try again</button></p>}
      {unavailableActiveCampaigns.length > 0 && <p role="status" className="mt-3 text-[13px] text-amber-300">{unavailableActiveCampaigns.length} campaign(s) have no sending-capable account. Reconnect the account in Settings or choose another sender in Edit campaign before continuing.</p>}

      {banner && (
        <div
          role={banner.ok ? "status" : "alert"}
          className={`mt-4 flex items-start gap-2.5 rounded-lg border px-4 py-3 text-[13px] ${
            banner.ok
              ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-300"
              : "border-rose-500/25 bg-rose-500/10 text-rose-300"
          }`}
        >
          {banner.ok ? (
            <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
          ) : (
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
          )}
          <p className="flex-1">{banner.text}</p>
          <button onClick={() => setBanner(null)} aria-label="Dismiss notice" className="text-slate-400 hover:text-slate-200">
            <X size={16} aria-hidden="true" />
          </button>
        </div>
      )}

      {totalFailed > 0 && (
        <div className="mt-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-xl border border-rose-500/40 bg-rose-950/40 p-4 text-[13px] text-rose-200 shadow-md">
          <div className="flex items-start sm:items-center gap-2.5">
            <AlertTriangle className="w-5 h-5 text-rose-400 shrink-0 mt-0.5 sm:mt-0" />
            <div>
              <p className="font-bold text-white">
                {totalFailed} failed lead{totalFailed > 1 ? "s" : ""} across your campaigns
              </p>
              <p className="text-[12px] text-rose-300">
                Review the individual delivery records, then retry the emails that are ready to continue.
              </p>
            </div>
          </div>
          <button
            onClick={() => retryAll.mutate()}
            disabled={retryAll.isPending || !canRetryAll}
            className="flex items-center justify-center gap-1.5 shrink-0 rounded-lg bg-rose-600 px-4 py-2 text-xs font-bold text-white hover:bg-rose-500 transition-colors shadow-sm disabled:cursor-not-allowed disabled:opacity-50"
          >
            <RotateCcw className={`w-3.5 h-3.5 ${retryAll.isPending ? "animate-spin" : ""}`} />
            {retryAll.isPending ? "Retrying..." : `Retry All Failed (${totalFailed})`}
          </button>
        </div>
      )}
      {unavailableFailedCampaigns.length > 0 && <p role="status" className="mt-2 text-[13px] text-amber-300">Reconnect a sending-capable account for each failed campaign before retrying all. Eligible campaigns can still be retried individually.</p>}

      <div className="campaign-workbench">
      <aside className="campaign-lifecycle-rail" aria-label="Campaign phases">
        <div className="campaign-rail-heading"><Send size={19} aria-hidden="true" /><h2>Your outreach</h2></div>
        <p className="campaign-rail-intro">Choose a phase to work through your campaigns.</p>
        <nav className="campaign-lifecycle-list">
          {LIFECYCLE_FILTERS.map(({ key, label, hint, icon: Icon }) => <button key={key} type="button" aria-pressed={filterStage === key} onClick={() => setFilterStage(key)}>
            <Icon size={17} aria-hidden="true" /><span><strong>{label}</strong><small>{hint}</small></span><b>{campaigns.data ? countsByStage[key] : "—"}</b>
          </button>)}
        </nav>
        <div className="campaign-rail-note"><Clock size={18} aria-hidden="true" /><p>Each follow-up starts its delay after the previous email is sent.</p></div>
      </aside>
      <section className="campaign-work-list" aria-label="Campaign runs">
      {/* Lifecycle navigation and search share the same filter state. */}
      {/* Filter Toolbar + Search + New Campaign */}
      <div className="campaign-work-list-heading"><div><h2>{LIFECYCLE_FILTERS.find((item) => item.key === filterStage)?.label}</h2><p>{filteredCampaigns.length} matching campaign{filteredCampaigns.length === 1 ? "" : "s"}</p></div><span className={`campaign-sync-note ${campaigns.isError ? "is-unavailable" : campaigns.isFetching ? "is-refreshing" : ""}`} role="status"><span aria-hidden="true" />{campaigns.isError ? "Updates unavailable" : campaigns.isFetching ? "Updating campaigns…" : "Updates every 15 seconds"}</span></div>
      <div className="campaign-toolbar">
        <div className="flex flex-1 flex-wrap items-center gap-2">
          {/* Search Box */}
          <div className="relative min-w-[220px] flex-1 sm:max-w-xs">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-slate-400 pointer-events-none" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              aria-label="Filter campaigns"
              placeholder="Search campaigns or sender…"
              className="w-full rounded-lg border border-line bg-surface pl-9 pr-8 py-2 text-[12.5px] text-white placeholder:text-slate-400 outline-none focus:border-indigo-400 focus:ring-1 focus:ring-indigo-400/40"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => setSearchQuery("")}
                aria-label="Clear campaign search"
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-white"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>


        </div>

        <span className="campaign-results-count" role="status">{filteredCampaigns.length} campaign{filteredCampaigns.length === 1 ? "" : "s"} in this view</span>
      </div>

      {building && (
        <CampaignBuilder
          sendingPaused={sendingPolicy.paused}
          sendingAllowed={sendingPolicy.allowed}
          onDone={(ok, text) => {
            setBuilding(false);
            setBanner({ ok, text });
            queryClient.invalidateQueries({ queryKey: ["campaigns"] });
          }}
          onCancel={() => setBuilding(false)}
        />
      )}

      {campaigns.isLoading && (
        <p className="mt-6 text-[13px] text-slate-300">Loading campaigns…</p>
      )}
      {campaigns.isError && <div role="alert" className="mt-5 rounded-xl border border-rose-400/20 bg-rose-500/10 p-4 text-sm text-rose-200">Campaigns could not be loaded. <button className="underline ml-2" onClick={() => void campaigns.refetch()}>Try again</button></div>}

      {campaigns.data && campaigns.data.length === 0 && !building && (
        <div className="mt-6 rounded-xl border border-line bg-surface p-8 text-center">
          <Send className="w-8 h-8 text-slate-400 mx-auto" />
          <p className="mt-3 text-[14px] font-semibold text-white">No campaigns yet.</p>
          <p className="mt-1 text-[12.5px] text-slate-300">
            Connect a sending account in Settings, then create your first outreach run.
          </p>
        </div>
      )}

      {/* Filter resulted in 0 items */}
      {campaigns.data && campaigns.data.length > 0 && filteredCampaigns.length === 0 && (
        <div className="mt-6 rounded-xl border border-line bg-surface p-8 text-center">
          <Filter className="w-6 h-6 text-slate-400 mx-auto" />
          <p className="mt-2.5 text-[14px] font-semibold text-white">No campaigns found in this view.</p>
          <p className="mt-1 text-[12.5px] text-slate-300">
            No campaigns matched the current filter ({filterStage})
            {searchQuery ? ` and query "${searchQuery}"` : ""}.
          </p>
          <button
            type="button"
            onClick={() => {
              setFilterStage("all");
              setSearchQuery("");
            }}
            className="mt-3 text-xs font-semibold text-indigo-400 underline hover:text-indigo-300"
          >
            Show all campaigns
          </button>
        </div>
      )}

      <div className="campaign-list mt-5">
        {filteredCampaigns.map(({ campaign: c }) => (
          <CampaignCard
            key={c.id}
            c={c}
            accountsById={accountsById}
            onPause={() => pause.mutate(c.id)}
            onResume={() => resume.mutate(c.id)}
            onContinueNow={() => continueNow.mutate(c.id)}
            sendingPaused={sendingPolicy.paused}
            sendingAllowed={campaignCanSend(c)}
            policyAllowsSending={sendingPolicy.allowed}
            onRemove={() => { if (window.confirm(`Delete campaign "${c.name}" and its queued outreach?`)) remove.mutate(c.id); }}
            actionsPending={pause.isPending || resume.isPending || continueNow.isPending || remove.isPending}
          />
        ))}
      </div>
      </section>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// One campaign card — progress + the Sends log + the Edit-pitch form
// ---------------------------------------------------------------------------

function CampaignCard({
  c,
  accountsById,
  onPause,
  onResume,
  onContinueNow,
  sendingPaused,
  sendingAllowed,
  policyAllowsSending,
  onRemove,
  actionsPending,
}: {
  c: Campaign;
  accountsById: Record<number, string>;
  onPause: () => void;
  onResume: () => void;
  onContinueNow: () => void;
  sendingPaused: boolean;
  sendingAllowed: boolean;
  policyAllowsSending: boolean;
  onRemove: () => void;
  actionsPending: boolean;
}) {
  const [showSends, setShowSends] = useState(false);
  type SendTab = "all" | "step0" | "followups" | "pending" | "failed" | "replied" | "bounced";
  const [sendView, setSendView] = useState<SendTab>("all");
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const queryClient = useQueryClient();

  const stage = getCampaignStage(c, sendingPaused);

  // The send log — every lead, its step, when it went out, opened, replied.
  const detail = useQuery({
    queryKey: ["campaign", c.id],
    queryFn: () => api.getCampaign(c.id),
    enabled: showSends || editing,
    refetchInterval: 15000,
  });
  const sends: CampaignSend[] = detail.data?.sends || [];
  const bounceQuery = useQuery({
    queryKey: ["campaign-bounces", c.id],
    queryFn: () => api.campaignBounces(c.id),
    enabled: showSends,
    refetchInterval: 15000,
  });
  const bounced = bounceQuery.data || [];
  const bounceEmails = new Set(bounced.map((b) => b.email.toLowerCase()));

  const step0Sends = sends.filter((s) => s.step === 0 && !bounceEmails.has(s.email.toLowerCase()));
  const followupSends = sends.filter((s) => s.step > 0 && !bounceEmails.has(s.email.toLowerCase()));
  const pendingSends = sends.filter((s) => s.state === "pending" && !bounceEmails.has(s.email.toLowerCase()));
  const failedSends = sends.filter((s) => s.state === "failed" && !bounceEmails.has(s.email.toLowerCase()));
  const repliedSends = sends.filter((s) => !!s.replied_at && !bounceEmails.has(s.email.toLowerCase()));
  const allNonBounced = sends.filter((s) => !bounceEmails.has(s.email.toLowerCase()));

  const visibleSends =
    sendView === "bounced"
      ? []
      : sendView === "failed"
      ? failedSends
      : sendView === "step0"
      ? step0Sends
      : sendView === "followups"
      ? followupSends
      : sendView === "pending"
      ? pendingSends
      : sendView === "replied"
      ? repliedSends
      : allNonBounced;

  const retryFailed = useMutation({
    mutationFn: () => {
      if (!sendingAllowed) throw new Error("Sending availability and a usable campaign sender must be confirmed before retrying.");
      return api.retryCampaignFailed(c.id);
    },
    onMutate: () => setNotice(null),
    onSuccess: (result) => {
      setNotice({ ok: true, text: result.retried ? `${result.retried} email${result.retried === 1 ? "" : "s"} re-queued.` : "No failed emails were ready to re-queue." });
      queryClient.invalidateQueries({ queryKey: ["campaigns"] });
      queryClient.invalidateQueries({ queryKey: ["campaign", c.id] });
    },
    onError: (error: Error) => setNotice({ ok: false, text: error.message }),
  });

  const retrySend = useMutation({
    mutationFn: (sendId: number) => {
      if (!sendingAllowed) throw new Error("Sending availability and a usable campaign sender must be confirmed before retrying.");
      return api.retryCampaignSend(c.id, sendId);
    },
    onMutate: () => setNotice(null),
    onSuccess: (result) => {
      setNotice({ ok: true, text: result.retried ? "Email re-queued." : "This email was not ready to re-queue." });
      queryClient.invalidateQueries({ queryKey: ["campaigns"] });
      queryClient.invalidateQueries({ queryKey: ["campaign", c.id] });
    },
    onError: (error: Error) => setNotice({ ok: false, text: error.message }),
  });

  const edit = useMutation({
    mutationFn: (input: CampaignUpdateInput) => api.updateCampaign(c.id, input),
    onSuccess: () => {
      setEditing(false);
      setNotice({ ok: true, text: "Campaign settings saved." });
      queryClient.invalidateQueries({ queryKey: ["campaigns"] });
      queryClient.invalidateQueries({ queryKey: ["campaign", c.id] });
    },
  });

  return (
    <div className="campaign-run rounded-xl border border-line bg-surface p-4 sm:p-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 flex-1">
          <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-start gap-2.5 sm:flex sm:flex-wrap sm:items-center">
            <h2 className="min-w-0 truncate text-[16px] font-bold text-white">{c.name}</h2>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold ${stage.badgeCls}`}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${stage.dotCls}`} />
              {stage.label}
            </span>
          </div>
          <p className="mt-1 text-[12.5px] text-slate-300 truncate">
            from <span className="text-white font-medium">{c.account_email || `account #${c.account_id}`}</span>
            {(c.account_emails?.length || 0) > 1 &&
              ` +${c.account_emails.length - 1} more`}
            {c.ai_compose ? " · Personalized outreach" : c.ai_personalize ? " · Personalized opening" : ""}
            {" · "}
            <span className="text-slate-300 font-medium">{stage.description || `Starts ${fmtLocal(c.start_at)}`}</span>
          </p>
        </div>
        <div className="grid w-full grid-cols-2 gap-2 sm:flex sm:w-auto sm:shrink-0 sm:flex-wrap sm:justify-end">
          <button
            onClick={() => {
              setShowSends((v) => !v);
              setEditing(false);
            }}
            className={`flex min-h-10 min-w-0 items-center justify-center gap-1.5 rounded-lg border px-3 py-1.5 text-center text-[12.5px] font-medium transition-colors ${
              showSends
                ? "border-indigo-400 text-white bg-indigo-600/30 font-semibold"
                : "border-line bg-canvas text-slate-200 hover:bg-line hover:text-white"
            }`}
          >
            <Eye className="w-3.5 h-3.5" />
            View emails
          </button>
          {c.failed > 0 && (
            <button
              onClick={() => retryFailed.mutate()}
              disabled={retryFailed.isPending || actionsPending || !sendingAllowed}
              title="Re-queue all failed sends in this campaign back to pending"
              className="flex min-h-10 min-w-0 items-center justify-center gap-1.5 rounded-lg border border-rose-500/50 bg-rose-500/20 px-3 py-1.5 text-center text-[12.5px] font-semibold text-rose-200 hover:bg-rose-500/30 transition-colors disabled:cursor-not-allowed disabled:opacity-45"
            >
              <RotateCcw className={`w-3.5 h-3.5 shrink-0 ${retryFailed.isPending ? "animate-spin" : ""}`} />
              Retry Failed ({c.failed})
            </button>
          )}
          {c.status !== "completed" && (
            <button
              onClick={() => {
                setEditing((v) => !v);
                setShowSends(false);
              }}
              className={`flex min-h-10 min-w-0 items-center justify-center gap-1.5 rounded-lg border px-3 py-1.5 text-center text-[12.5px] font-medium transition-colors ${
                editing
                  ? "border-indigo-400 text-white bg-indigo-600/30 font-semibold"
                  : "border-line bg-canvas text-slate-200 hover:bg-line hover:text-white"
              }`}
            >
              <Pencil className="w-3.5 h-3.5 shrink-0" />
              Edit campaign
            </button>
          )}
          {(c.status === "running" || c.status === "scheduled") && (
            <button
              onClick={onPause}
              disabled={actionsPending}
              className="flex min-h-10 items-center justify-center gap-1.5 rounded-lg border border-line bg-canvas px-3 py-1.5 text-[12.5px] font-medium text-slate-200 hover:bg-line hover:text-white"
            >
              <Pause className="w-3.5 h-3.5" />
              Pause
            </button>
          )}
          {c.status === "paused" && (
            <button
              onClick={onResume}
              disabled={actionsPending || !sendingAllowed}
              className="flex min-h-10 items-center justify-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 py-1.5 text-[12.5px] font-semibold text-emerald-200 hover:bg-emerald-500/25 disabled:cursor-not-allowed disabled:opacity-45"
            >
              <Play className="w-3.5 h-3.5" />
              Resume
            </button>
          )}
          {c.status !== "completed" && (
            <button
              onClick={onContinueNow}
              disabled={actionsPending || !sendingAllowed || (c.status === "paused" && c.paused_reason !== "user")}
              title={sendingPaused
                ? "Sending is paused in Admin settings"
                : !sendingAllowed ? "Sending availability and a usable campaign sender are required"
                : c.status === "paused" && c.paused_reason !== "user"
                ? PAUSE_REASONS[c.paused_reason || ""] || "This campaign cannot continue yet"
                : "Start today's eligible emails now"}
              className="flex min-h-10 min-w-0 items-center justify-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/20 px-3 py-1.5 text-[12.5px] font-semibold text-emerald-100 hover:bg-emerald-500/30 disabled:cursor-not-allowed disabled:opacity-45"
            >
              <Play className="h-3.5 w-3.5 shrink-0" />
              Continue now
            </button>
          )}
          <button
            onClick={onRemove}
            disabled={actionsPending}
            aria-label={`Delete campaign ${c.name}`}
            className="flex min-h-10 items-center justify-center gap-1.5 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-1.5 text-[12.5px] font-medium text-rose-300 hover:bg-rose-500/20"
          >
            <Trash2 className="w-3.5 h-3.5" />
            <span className="sm:hidden">Delete</span>
          </button>
        </div>
      </div>

      {notice && <div role={notice.ok ? "status" : "alert"} className={`mt-4 rounded-lg border px-4 py-3 text-[13px] ${notice.ok ? "border-emerald-500/25 bg-positive-soft text-emerald-300" : "border-rose-500/25 bg-rose-500/10 text-rose-300"}`}>{notice.text}</div>}

      {/* Dual-Stage Lifecycle Tracker */}
      <div className="campaign-stage-track mt-4 grid grid-cols-1 md:grid-cols-2 gap-3">
        {/* Stage 1: 1st Cold Email */}
        <div className={`rounded-xl border p-3.5 transition-colors ${
          stage.step0Done
            ? "border-emerald-500/40 bg-positive-soft"
            : stage.key === "initial_sending"
            ? "border-indigo-500/40 bg-accent-soft"
            : "border-line bg-canvas"
        }`}>
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <div className={`flex h-6 w-6 items-center justify-center rounded-md ${
                stage.step0Done ? "bg-emerald-500/25 text-emerald-300" : "bg-indigo-500/25 text-indigo-300"
              }`}>
                <Mail className="h-3.5 w-3.5" />
              </div>
              <span className="text-[13px] font-semibold text-white">Initial email</span>
            </div>
            {stage.step0Done ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/20 px-2.5 py-0.5 text-[11px] font-bold text-emerald-300">
                <CheckCheck className="h-3 w-3" /> Finished · {stage.step0Pct}% sent
              </span>
            ) : (
              <span className="rounded-full bg-indigo-500/20 px-2.5 py-0.5 text-[11px] font-bold text-indigo-300">
                {stage.step0Pct}% sent
              </span>
            )}
          </div>

          <div className="mt-3 h-2 overflow-hidden rounded-full bg-line">
            <div
              className={`h-full rounded-full transition-all duration-500 ${
                stage.step0Done ? "bg-emerald-400" : "bg-indigo-400"
              }`}
              style={{ width: `${stage.step0Pct}%` }}
            />
          </div>

          <div className="mt-2.5 flex items-center justify-between text-[12px]">
            <span>
              <strong className="text-white font-semibold">{stage.step0Sent}</strong> <span className="text-slate-300 font-medium">sent</span> · <span className="text-slate-300 font-medium">{stage.step0Pending} remaining</span>
            </span>
            <div className="flex items-center gap-2">
              {stage.step0Failed > 0 && <span className="text-rose-300 font-semibold">{stage.step0Failed} failed</span>}
              <span className="text-slate-300 font-medium">Total: {stage.step0Total}</span>
            </div>
          </div>
        </div>

        {/* Stage 2: Follow-up Ladder */}
        <div className={`rounded-xl border p-3.5 transition-colors ${
          !stage.hasFollowups
            ? "border-line bg-surface opacity-75"
            : stage.followupDone
            ? "border-emerald-500/40 bg-positive-soft"
            : stage.key === "waiting_followup"
            ? "border-amber-500/40 bg-warning-soft"
            : stage.key === "followup_sending"
            ? "border-purple-500/40 bg-accent-soft"
            : "border-line bg-canvas"
        }`}>
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <div className={`flex h-6 w-6 items-center justify-center rounded-md ${
                !stage.hasFollowups
                  ? "bg-canvas text-slate-400"
                  : stage.followupDone
                  ? "bg-emerald-500/25 text-emerald-300"
                  : stage.key === "waiting_followup"
                  ? "bg-amber-500/25 text-amber-300"
                  : "bg-purple-500/25 text-purple-300"
              }`}>
                <Clock className="h-3.5 w-3.5" />
              </div>
              <div className="flex items-center gap-1.5">
                <span className="text-[13px] font-semibold text-white">Follow-ups</span>
                {stage.hasFollowups && (
                  <span className="rounded bg-line px-2 py-0.5 text-[10.5px] font-semibold text-slate-200">
                    {stage.followupCount} step{stage.followupCount > 1 ? "s" : ""}
                  </span>
                )}
              </div>
            </div>
            {!stage.hasFollowups ? (
              <span className="text-[11.5px] text-slate-400 font-medium">No follow-ups</span>
            ) : stage.followupDone ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/20 px-2.5 py-0.5 text-[11px] font-bold text-emerald-300">
                <CheckCheck className="h-3 w-3" /> Finished · {stage.followupPct}% sent
              </span>
            ) : stage.key === "waiting_followup" ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-amber-400/20 px-2.5 py-0.5 text-[11px] font-bold text-amber-200">
                Scheduled delay
              </span>
            ) : !stage.step0Done ? (
              <span className="text-[11.5px] text-slate-400 font-medium">Queued after 1st email</span>
            ) : (
              <span className="rounded-full bg-purple-500/20 px-2.5 py-0.5 text-[11px] font-bold text-purple-300">
                {stage.followupPct}% sent
              </span>
            )}
          </div>

          {stage.hasFollowups ? (
            <>
              <div className="mt-3 h-2 overflow-hidden rounded-full bg-line">
                <div
                  className={`h-full rounded-full transition-all duration-500 ${
                    stage.followupDone
                      ? "bg-emerald-400"
                      : stage.key === "waiting_followup"
                      ? "bg-amber-400"
                      : "bg-purple-400"
                  }`}
                  style={{ width: `${stage.followupPct}%` }}
                />
              </div>

              <div className="mt-2.5 flex items-center justify-between text-[12px]">
                <span>
                  {stage.key === "waiting_followup" && stage.nextFollowupAt ? (
                    <span className="text-amber-200 font-semibold">
                      Next send: {fmtLocal(stage.nextFollowupAt)}
                    </span>
                  ) : (
                    <span>
                      <strong className="text-white font-semibold">{stage.followupSent}</strong> <span className="text-slate-300 font-medium">sent</span> · <span className="text-slate-300 font-medium">{stage.followupPending} remaining</span>
                    </span>
                  )}
                </span>
                <div className="flex items-center gap-2">
                  {c.replied > 0 && <span className="text-amber-300 font-bold">{c.replied} replied</span>}
                  <span className="text-slate-300 font-medium">Total: {stage.followupTotal}</span>
                </div>
              </div>
            </>
          ) : (
            <p className="mt-2.5 text-[12px] text-slate-400 font-medium">
              Single-email campaign without automated follow-up steps.
            </p>
          )}
        </div>
      </div>

      {/* Aggregate Stats Summary */}
      <div className="mt-3 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[12px] text-slate-300">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span>Sent: <strong className="text-white font-bold">{c.sent}</strong> / {c.sent + c.pending + c.failed + c.skipped}</span>
          {c.replied > 0 && <span>· <span className="font-bold text-amber-300">{c.replied} replied</span></span>}
          {c.bounced > 0 && <span>· <span className="font-bold text-rose-300">{c.bounced} bounced</span></span>}
          {c.failed > 0 && <span>· <span className="text-rose-300 font-medium">{c.failed} failed</span></span>}
          {c.skipped > 0 && <span>· <span className="text-slate-400">{c.skipped} skipped</span></span>}
        </div>
        <span className="text-slate-300 font-medium">Pacing: max {c.daily_limit}/day</span>
      </div>

      {editing && (detail.isLoading ? <p className="mt-4 text-slate-500">Loading campaign…</p> : detail.isError || !detail.data ? <p className="mt-4 text-rose-400">Could not load campaign settings.</p> : <EditCampaignForm key={c.id} c={detail.data} sendingAllowed={policyAllowsSending} onSave={(input) => edit.mutate(input)} saving={edit.isPending} error={edit.error instanceof ApiError ? edit.error.message : edit.isError ? "Could not save campaign" : ""} />)}

      {showSends && (
        <div className="mt-4">
          {detail.isLoading ? (
            <p className="text-[12.5px] text-slate-400">Loading sends…</p>
          ) : detail.isError ? (
            <p className="text-[12.5px] text-rose-400">Could not load sends.</p>
          ) : (
            <>
            <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-7" role="tablist" aria-label={`Recipients in ${c.name}`}>
              {([
                { key: "all", label: "All Sends", count: allNonBounced.length },
                { key: "step0", label: "1st Email", count: step0Sends.length },
                { key: "followups", label: "Follow-ups", count: followupSends.length },
                { key: "pending", label: "Queued", count: pendingSends.length },
                { key: "failed", label: "Failed", count: failedSends.length },
                { key: "replied", label: "Replied", count: repliedSends.length },
                { key: "bounced", label: "Bounced", count: bounced.length },
              ] as const).map(({ key, label, count }) => (
                <button
                  key={key}
                  role="tab"
                  aria-selected={sendView === key}
                  onClick={() => setSendView(key)}
                  className={`min-h-10 rounded-lg border px-3 text-left text-xs font-semibold transition-all ${
                    sendView === key
                      ? "border-indigo-400 bg-indigo-600/30 text-white shadow-sm"
                      : "border-line bg-canvas text-slate-200 hover:border-slate-600 hover:text-white"
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span>{label}</span>
                    <span className="ml-1 rounded bg-line px-1.5 py-0.5 text-[10.5px] font-bold text-slate-200">{count}</span>
                  </div>
                </button>
              ))}
            </div>
            {sendView === "bounced" ? <div className="overflow-x-auto rounded-lg border border-line bg-surface">
              {bounceQuery.isError && <p className="p-3 text-xs text-rose-300">Could not load bounced addresses.</p>}
              {bounceQuery.isLoading && <p className="p-3 text-xs text-slate-400">Loading bounces…</p>}
              {!bounceQuery.isLoading && !bounceQuery.isError && bounced.length === 0 && <p className="p-3 text-xs text-slate-400">No recorded bounces for this campaign.</p>}
              {bounced.map((b) => <div key={b.email} className="grid gap-1 border-b border-line p-3 text-xs last:border-0 sm:grid-cols-[minmax(0,1fr)_auto_auto] sm:gap-4"><span className="break-all text-slate-200">{b.email}</span><span className="text-slate-300">{fmtLocal(b.bounced_at)}</span><span className="text-rose-300 font-medium">{b.reason || "Hard bounce"}</span></div>)}
            </div> : <div className="overflow-x-auto rounded-lg border border-line bg-surface">
              <table className="w-full text-[12px]">
                <thead>
                  <tr className="text-left text-slate-200 bg-canvas border-b border-line font-semibold">
                    <th className="px-3 py-2.5">Lead</th>
                    <th className="px-3 py-2.5">Stage / Step</th>
                    <th className="px-3 py-2.5">Status</th>
                    <th className="px-3 py-2.5">Sent</th>
                    <th className="px-3 py-2.5">Follow-up due</th>
                    <th className="px-3 py-2.5">Opened</th>
                    <th className="px-3 py-2.5">Replied</th>
                    <th className="px-3 py-2.5">Sent From / Reply To</th>
                    <th className="px-3 py-2.5 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleSends.map((s) => {
                    const st = bounceEmails.has(s.email.toLowerCase())
                      ? { label: "Bounced", cls: "bg-rose-500/20 text-rose-300 border border-rose-500/40" }
                      : sendStatus(s);
                    return (
                      <tr key={s.id} className="border-b border-line last:border-0 hover:bg-canvas">
                        <td className="px-3 py-2.5 text-white font-medium whitespace-nowrap">{s.email}</td>
                        <td className="px-3 py-2.5 whitespace-nowrap">
                          {s.step === 0 ? (
                            <span className="rounded-md border border-indigo-500/40 bg-indigo-500/20 px-2 py-0.5 text-[11px] font-semibold text-indigo-200">
                              1st Email
                            </span>
                          ) : (
                            <span className="rounded-md border border-purple-500/40 bg-purple-500/20 px-2 py-0.5 text-[11px] font-semibold text-purple-200">
                              Follow-up #{s.step}
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-2.5 whitespace-nowrap">
                          <span
                            className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${st.cls}`}
                            title={s.error || undefined}
                          >
                            {st.label}
                          </span>
                          {s.state === "failed" && s.error && (
                            <span className="block max-w-[150px] truncate text-[10px] text-rose-400 font-mono mt-0.5" title={s.error}>
                              {s.error}
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-2.5 text-slate-300 whitespace-nowrap">
                          {fmtLocal(s.sent_at) || "—"}
                        </td>
                        <td className="px-3 py-2.5 whitespace-nowrap">
                          {s.state === "pending" && s.not_before ? (
                            <span className="font-mono text-[11.5px] font-semibold text-amber-300">
                              {fmtLocal(s.not_before)}
                            </span>
                          ) : (
                            <span className="text-slate-500">—</span>
                          )}
                        </td>
                        <td className="px-3 py-2.5 whitespace-nowrap">
                          {s.opened_at ? (
                            <span className="text-emerald-300 font-medium">
                              {fmtLocal(s.opened_at)}
                              {s.opened_count > 1 && ` (${s.opened_count}x)`}
                            </span>
                          ) : s.state === "sent" ? (
                            <span className="text-slate-400">Not yet</span>
                          ) : (
                            <span className="text-slate-500">—</span>
                          )}
                        </td>
                        <td className="px-3 py-2.5 whitespace-nowrap">
                          {s.replied_at ? (
                            <span className="text-amber-300 font-semibold">{fmtLocal(s.replied_at)}</span>
                          ) : (
                            <span className="text-slate-500">—</span>
                          )}
                        </td>
                        <td className="min-w-48 max-w-80 px-3 py-2.5">
                          <span className="flex items-start gap-1.5 font-medium text-slate-200">
                            <Mail className="h-3 w-3 text-indigo-400 shrink-0" />
                            <SenderIdentity sender={{ ...s,
                              sender_email: s.sender_email || accountsById[s.account_id] || "",
                              sender_deleted: s.sender_deleted ?? (s.account_id > 0 && !accountsById[s.account_id]),
                            }} planned={!s.sent_at && s.state !== "sent"} />
                          </span>
                        </td>
                        <td className="px-3 py-2.5 text-right whitespace-nowrap">
                          {s.state === "failed" ? (
                            <button
                              onClick={() => retrySend.mutate(s.id)}
                              disabled={retrySend.isPending || !sendingAllowed}
                              title={s.error ? `Error: ${s.error}. Click to retry.` : "Retry this send"}
                              className="inline-flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/20 px-2 py-1 text-[11px] font-semibold text-rose-200 hover:bg-rose-500/30 transition-colors disabled:opacity-50"
                            >
                              <RotateCcw className={`w-3 h-3 ${retrySend.isPending ? "animate-spin" : ""}`} />
                              Retry
                            </button>
                          ) : (
                            <span className="text-slate-500">—</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                  {visibleSends.length === 0 && (
                    <tr>
                      <td colSpan={9} className="px-3 py-5 text-center text-slate-400">
                        No emails in this view.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            }
            </>
          )}
          <p className="mt-2 text-[11.5px] text-slate-400">
            "Opened" comes from the tracking image in the email — a signal, not
            a proof (some inboxes block or pre-fetch images). "Not yet" means
            no open recorded so far.
          </p>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Edit every setting that affects future sends, including active campaigns.
// ---------------------------------------------------------------------------

function EditCampaignForm({
  c,
  sendingAllowed,
  onSave,
  saving,
  error,
}: {
  c: Campaign & { sends: CampaignSend[]; followups: FollowupInput[] };
  sendingAllowed: boolean;
  onSave: (input: CampaignUpdateInput) => void;
  saving: boolean;
  error: string;
}) {
  const [name, setName] = useState(c.name);
  const [subject, setSubject] = useState(c.subject);
  const [body, setBody] = useState(c.body);
  const [accountId, setAccountId] = useState(c.account_id);
  const [extraIds, setExtraIds] = useState(c.account_ids.filter((id) => id !== c.account_id));
  const [aiPersonalize, setAiPersonalize] = useState(c.ai_personalize);
  const [aiCompose, setAiCompose] = useState(c.ai_compose || false);
  const [aiSignature, setAiSignature] = useState(c.ai_signature || "");
  const [startAt, setStartAt] = useState(localDateTime(c.start_at));
  const [dailyLimit, setDailyLimit] = useState(c.daily_limit);
  const [delayMin, setDelayMin] = useState(c.delay_min_s);
  const [delayMax, setDelayMax] = useState(c.delay_max_s);
  const [followups, setFollowups] = useState<Array<FollowupInput & { on: boolean }>>(
    [0, 1].map((index) => ({
      on: !!c.followups[index],
      after_days: c.followups[index]?.after_days ?? [3, 7][index],
      subject: c.followups[index]?.subject ?? "",
      body: c.followups[index]?.body ?? "",
    })),
  );
  const [replaceAudience, setReplaceAudience] = useState(false);
  const [folder, setFolder] = useState("*");
  const [recommendation, setRecommendation] = useState("contact_now");
  const [testEmail, setTestEmail] = useState("");
  const [testResult, setTestResult] = useState<{ ok: boolean; text: string } | null>(null);
  const accounts = useQuery({ queryKey: ["email-accounts"], queryFn: () => api.emailAccounts() });
  const connectedAccounts = accounts.isSuccess ? (accounts.data || []).filter(canSendFromAccount) : [];
  const connectedIds = new Set(connectedAccounts.map((account) => account.id));
  const selectedAccountIsConnected = connectedIds.has(accountId);
  const oldAccount = accounts.data?.find((account) => account.id === accountId);
  const unavailableExtras = extraIds.filter((id) => !connectedIds.has(id));
  const folders = useQuery({ queryKey: ["folders"], queryFn: () => api.listFolders() });
  const pool = useQuery({
    queryKey: ["campaign-pool", folder, recommendation],
    queryFn: async () => {
      const all: Awaited<ReturnType<typeof api.listLeads>> = [];
      for (let offset = 0; ; offset += 1000) {
        const page = await api.listLeads({ folder, recommendation: recommendation || undefined, limit: 1000, offset });
        all.push(...page);
        if (page.length < 1000) return all;
      }
    },
    enabled: replaceAudience,
  });
  const updateFollowup = (index: number, changes: Partial<FollowupInput & { on: boolean }>) =>
    setFollowups((rows) => rows.map((row, i) => i === index ? { ...row, ...changes } : row));
  const testSend = useMutation({
    mutationFn: () => {
      if (!sendingAllowed || !selectedAccountIsConnected) throw new Error("Sending availability and a sending-capable account are required.");
      return api.campaignTestSend({ account_id: accountId, to_email: testEmail.trim(), subject, body });
    },
    onSuccess: (r) => setTestResult({ ok: true, text: r.sent ? `Sent to ${r.to} — check your inbox and spam folder.` : "Sending is in dry-run mode. No test email was sent." }),
    onError: (e) => setTestResult({ ok: false, text: e instanceof Error ? e.message : "Test send failed" }),
  });
  const activeFollowups = followups.filter((row, index) => row.on && (index === 0 || followups.slice(0, index).every((previous) => previous.on)));
  const validFollowups = activeFollowups.every((row) => isIntegerWithin(row.after_days, 1, 30));
  const canSave =
    name.trim() !== "" && subject.trim() !== "" && body.trim() !== "" &&
    (!aiCompose || aiSignature.trim() !== "") &&
    selectedAccountIsConnected && !!startAt && !Number.isNaN(new Date(startAt).getTime()) &&
    isIntegerWithin(dailyLimit, 1, 200) && isIntegerWithin(delayMin, 20, 3600) &&
    isIntegerWithin(delayMax, 20, 7200) && delayMax >= delayMin && validFollowups &&
    (!replaceAudience || (!!pool.data?.length && !pool.isFetching && !pool.isError)) && !saving;
  const save = () => {
    const followupSettings = activeFollowups.map(({ after_days, subject: s, body: b }) => ({ after_days, subject: s, body: b }));
    const currentFollowups = c.followups.map(({ after_days, subject: s, body: b }) => ({ after_days, subject: s, body: b }));
    onSave({
      name: name.trim(), subject, body, account_id: accountId,
      account_ids: extraIds.filter((id) => id !== accountId && connectedIds.has(id)),
      ...(startAt !== localDateTime(c.start_at) ? { start_at: new Date(startAt).toISOString() } : {}),
      daily_limit: dailyLimit, delay_min_s: delayMin, delay_max_s: delayMax,
      ai_personalize: aiPersonalize,
      ai_compose: aiCompose,
      ai_signature: aiSignature,
      ...(JSON.stringify(followupSettings) !== JSON.stringify(currentFollowups)
        ? { followups: followupSettings } : {}),
      ...(replaceAudience ? { emails: (pool.data || []).map((lead) => lead.email) } : {}),
    });
  };

  return (
    <div className="mt-4 rounded-lg border border-indigo-500/20 bg-white/[0.02] p-3.5">
      <p className="text-[12px] font-semibold text-slate-300">Edit campaign</p>
      <p className="mt-1 text-[11.5px] text-slate-500">
        Changes apply to emails still waiting to send, including a running campaign. Already sent emails keep their history.
      </p>
      <div className="mt-2.5 space-y-2">
        <input aria-label="Campaign name"
          className={INPUT}
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Campaign name"
        />
        <label className="block text-xs text-slate-400">{aiCompose ? "Campaign goal / subject direction" : "Subject"}</label>
        <input aria-label={aiCompose ? "Campaign goal / subject direction" : "Subject"}
          className={INPUT}
          value={subject}
          onChange={(e) => setSubject(e.target.value)}
          placeholder={aiCompose ? "e.g. Introduce our estimating service" : "Subject"}
        />
        <label className="block text-xs text-slate-400">{aiCompose ? "Your offer and instructions for AI" : "Email script"}</label>
        <textarea aria-label={aiCompose ? "Your offer and instructions for AI" : "Email script"}
          className={`${INPUT} h-32 resize-y`}
          value={body}
          onChange={(e) => setBody(e.target.value)}
          placeholder={aiCompose ? "What do you offer? Include only claims AI may make about your business." : "Email script"}
        />
        {aiCompose ? <label className="block text-xs text-slate-400">Text after Best regards,
          <textarea className={`${INPUT} mt-1 h-20 resize-y`} maxLength={2000} value={aiSignature} onChange={(e) => setAiSignature(e.target.value)} placeholder="Your name, company and contact details" />
        </label> : <><div className="flex flex-wrap gap-1.5">{TEMPLATE_VARS.map((v) => <code key={v} className="rounded bg-white/[0.05] px-1.5 py-0.5 text-[11px] text-slate-400">{v}</code>)}</div>
        <label className="flex items-center gap-2 text-[12.5px] text-slate-300"><input type="checkbox" checked={aiPersonalize} onChange={(e) => setAiPersonalize(e.target.checked)} /> AI opening line from verified lead facts</label></>}
        {!aiCompose && <label className="block text-xs text-slate-400">Follow-up sign-off (optional)
          <textarea className={`${INPUT} mt-1 h-20 resize-y`} maxLength={2000} value={aiSignature} onChange={(e) => setAiSignature(e.target.value)} placeholder="Name, title and company. Blank uses the sign-off in your email script." />
        </label>}
        <label className="flex items-center gap-2 text-[12.5px] text-slate-300"><input type="checkbox" checked={aiCompose} onChange={(e) => setAiCompose(e.target.checked)} /> Prepare each email from verified research</label>
        {!aiCompose && <div className="mt-2.5">
          <SpamPanel
            subject={subject}
            body={body}
            onApply={(s, b) => {
              setSubject(s);
              setBody(b);
            }}
          />
        </div>}
        {!aiCompose && <div className="rounded-lg border border-white/5 p-3">
          <p className="text-[12px] font-semibold text-slate-300">Inbox spam check (optional)</p>
          <div className="mt-2 flex flex-col gap-2 sm:flex-row"><input aria-label="Test recipient email" type="email" className={INPUT} value={testEmail} onChange={(e) => setTestEmail(e.target.value)} placeholder="you@example.com" /><button className="min-h-10 w-full shrink-0 rounded-lg border border-white/10 px-4 text-[12.5px] text-slate-200 disabled:opacity-50 sm:w-auto" disabled={testSend.isPending || !sendingAllowed || !selectedAccountIsConnected || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(testEmail.trim()) || !subject.trim() || !body.trim()} onClick={() => testSend.mutate()}>{testSend.isPending ? "Sending…" : "Send test"}</button></div>
          {testResult && <p className={`mt-2 text-[12px] ${testResult.ok ? "text-emerald-400" : "text-rose-400"}`}>{testResult.text}</p>}
        </div>}
        <div className="rounded-lg border border-white/5 p-3">
          <p className="text-[12px] font-semibold text-slate-300">Sending accounts</p>
          <p className="mt-1 text-[11.5px] text-slate-400">Choose the sending account for future sends. Already sent emails keep their original sender. Saving will not resume a paused campaign.</p>
          <select aria-label="Primary sending account" className={`${INPUT} mt-2`} value={accountId} disabled={accounts.isLoading} onChange={(e) => { const id = Number(e.target.value); setAccountId(id); setExtraIds((prev) => prev.filter((x) => x !== id)); }}>
            {!selectedAccountIsConnected && <option value={accountId} disabled>{oldAccount ? `${oldAccount.email} (reconnect required)` : `Previous sending account removed (#${accountId}) — choose another`}</option>}
            {connectedAccounts.map((a) => <option key={a.id} value={a.id}>{a.email}</option>)}
          </select>
          {accounts.isError && <p role="alert" className="mt-2 text-[12px] text-rose-300">Sending account permissions could not be checked. <button type="button" className="min-h-11 underline" onClick={() => void accounts.refetch()}>Try again</button></p>}
          {!selectedAccountIsConnected && accounts.isSuccess && <p role="alert" className="mt-2 text-[12px] text-amber-300">Select an account with sending permission before saving. Reconnect Gmail in Settings if sending permission is missing.</p>}
          {unavailableExtras.length > 0 && <p className="mt-2 text-[11.5px] text-amber-300">{unavailableExtras.length} removed or disconnected extra sending account(s) will be dropped when you save.</p>}
          <div className="mt-2 space-y-1">{connectedAccounts.filter((a) => a.id !== accountId).map((a) => <label key={a.id} className="flex gap-2 text-[12px] text-slate-300"><input type="checkbox" checked={extraIds.includes(a.id)} onChange={(e) => setExtraIds((prev) => e.target.checked ? (prev.filter((id) => connectedIds.has(id)).length >= 4 ? prev : [...prev, a.id]) : prev.filter((id) => id !== a.id))} /> Also send from {a.email}</label>)}</div>
        </div>
        <div className="rounded-lg border border-white/5 p-3">
          <p className="text-[12px] font-semibold text-slate-300">Follow-ups (optional)</p>
          <p className="mt-1 text-[11.5px] text-slate-400">Choose the timing. Follow-ups use the lead research and the previous email. Optional direction is available below. Replies stop the ladder.</p>
          <div className="mt-2 space-y-2">{followups.map((row, index) => (index === 0 || followups[index - 1].on) && <FollowupEditor key={index} label={`Follow-up ${index + 1}`} on={row.on} setOn={(v) => updateFollowup(index, { on: v })} days={row.after_days} setDays={(v) => updateFollowup(index, { after_days: v })} subject={row.subject} setSubject={(v) => updateFollowup(index, { subject: v })} body={row.body} setBody={(v) => updateFollowup(index, { body: v })} input={INPUT} />)}</div>
        </div>
        <div className="rounded-lg border border-white/5 p-3">
          <label className="flex gap-2 text-[12.5px] text-slate-300"><input type="checkbox" checked={replaceAudience} onChange={(e) => setReplaceAudience(e.target.checked)} /> Replace unsent lead selection</label>
          <p className="mt-1 text-[11.5px] text-slate-500">Leave unchecked to keep the current queue. Sent emails remain in history.</p>
          {replaceAudience && <><div className="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2"><select aria-label="Choose leads from" className={INPUT} value={folder} onChange={(e) => setFolder(e.target.value)}><option value="*">All leads</option>{(folders.data?.folders || []).map((f) => <option key={f.name} value={f.name}>{f.name} ({f.count})</option>)}</select><select aria-label="Lead quality" className={INPUT} value={recommendation} onChange={(e) => setRecommendation(e.target.value)}><option value="">Any recommendation</option><option value="contact_now">Contact now</option><option value="nurture">Nurture</option></select></div>{pool.isError ? <p role="alert" className="mt-2 text-[12px] text-rose-300">Could not load the replacement audience. <button type="button" className="min-h-11 underline" onClick={() => void pool.refetch()}>Try again</button></p> : <p className="mt-2 text-[12px] text-slate-400">{pool.isFetching ? "Counting leads…" : `${pool.data?.length || 0} leads selected`}</p>}{folders.isError && <p role="alert" className="mt-2 text-[12px] text-rose-300">Folder choices could not be loaded. <button type="button" className="min-h-11 underline" onClick={() => void folders.refetch()}>Try again</button></p>}</>}
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3"><label className="text-[12px] text-slate-400">Start (your local time)<input aria-label="Start (your local time)" type="datetime-local" className={`${INPUT} mt-1`} value={startAt} onChange={(e) => setStartAt(e.target.value)} /></label><label className="text-[12px] text-slate-400">Daily limit (per sending account)<input aria-label="Daily limit (per sending account)" type="number" min={1} max={200} className={`${INPUT} mt-1`} value={dailyLimit} onChange={(e) => setDailyLimit(Number(e.target.value))} /></label></div>
        <DelayFields min={delayMin} max={delayMax} setMin={setDelayMin} setMax={setDelayMax} />
        {error && <p className="text-[12px] text-rose-400">{error}</p>}
        <div className="flex justify-end gap-2">
          <button
            onClick={save}
            disabled={!canSave}
            className="min-h-10 w-full rounded-lg bg-indigo-600 px-4 py-2 text-[12.5px] font-semibold text-white hover:bg-indigo-500 disabled:opacity-50 sm:w-auto"
          >
            {saving ? "Saving…" : "Save campaign"}
          </button>
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Spam risk analyzer — live score, the mistakes behind it, one-click fix
// ---------------------------------------------------------------------------

const SPAM_LEVEL_STYLES: Record<string, { chip: string; bar: string; label: string }> = {
  low: {
    chip: "bg-emerald-500/15 text-emerald-300",
    bar: "bg-emerald-500",
    label: "Low risk",
  },
  medium: {
    chip: "bg-amber-500/15 text-amber-300",
    bar: "bg-amber-500",
    label: "Medium risk",
  },
  high: {
    chip: "bg-rose-500/15 text-rose-300",
    bar: "bg-rose-500",
    label: "High risk",
  },
};

const SPAM_SEVERITY_DOT: Record<string, string> = {
  high: "bg-rose-400",
  medium: "bg-amber-400",
  low: "bg-slate-400",
};

function SpamPanel({
  subject,
  body,
  onApply,
}: {
  subject: string;
  body: string;
  onApply: (subject: string, body: string) => void;
}) {
  // Debounced copy of the draft — the analyzer sees the script only after
  // the user stops typing, not on every keystroke.
  const [debounced, setDebounced] = useState({ subject, body });
  useEffect(() => {
    const t = setTimeout(() => setDebounced({ subject, body }), 600);
    return () => clearTimeout(t);
  }, [subject, body]);

  const [fixed, setFixed] = useState<string | null>(null);
  // What the last one-click fix applied — the banner survives until the
  // user edits AWAY from that text (a manual edit clears it).
  const appliedRef = useRef<{ subject: string; body: string } | null>(null);

  const check = useQuery({
    queryKey: ["spam-check", debounced.subject, debounced.body],
    queryFn: () => api.spamCheck(debounced),
    enabled: debounced.subject.trim() !== "" && debounced.body.trim() !== "",
  });

  const improve = useMutation({
    mutationFn: () => api.spamImprove({ subject, body }),
    onSuccess: (r) => {
      appliedRef.current = { subject: r.subject, body: r.body };
      onApply(r.subject, r.body);
      setFixed(
        r.method === "ai"
          ? "Rewritten by AI with the spam triggers removed — review it above."
          : `Fixed: ${r.notes.join("; ") || "spam triggers removed"}`,
      );
    },
    onError: () => setFixed(null),
  });

  // A manual edit after a fix clears the confirmation banner.
  useEffect(() => {
    const applied = appliedRef.current;
    if (applied && (subject !== applied.subject || body !== applied.body)) {
      appliedRef.current = null;
      setFixed(null);
    }
  }, [subject, body]);

  const r = check.data;
  const style = r ? SPAM_LEVEL_STYLES[r.level] || SPAM_LEVEL_STYLES.low : null;

  return (
    <div className="rounded-lg border border-white/5 bg-white/[0.02] p-3.5">
      <div className="flex items-center justify-between">
        <p className="flex items-center gap-2 text-[12px] font-semibold text-slate-300">
          <ShieldCheck className="w-4 h-4 text-indigo-400" />
          Spam risk
        </p>
        {r && style && (
          <span
            className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${style.chip}`}
          >
            {style.label} · {r.score}%
          </span>
        )}
      </div>

      {check.isLoading && (
        <p className="mt-2 text-[11.5px] text-slate-500">
          Analyzing the script… (AI reads it like a deliverability expert,
          this can take a few seconds)
        </p>
      )}

      {check.isError && (
        <p role="alert" className="mt-2 text-[11.5px] text-rose-400">
          Could not analyze. <button type="button" disabled={check.isFetching} className="min-h-11 underline disabled:opacity-50" onClick={() => void check.refetch()}>Try again</button>
        </p>
      )}

      {improve.isError && <p role="alert" className="mt-2 text-[12px] text-rose-400">{improve.error instanceof ApiError ? improve.error.message : "Could not improve the script. Try again."}</p>}

      {!check.isLoading && !check.data &&
        (subject.trim() === "" || body.trim() === "") && (
          <p className="mt-2 text-[11.5px] text-slate-500">
            Type a subject and a script — the spam risk appears here as you
            write.
          </p>
        )}

      {r && style && (
        <>
          <div className="mt-2.5 h-1.5 rounded-full bg-white/5 overflow-hidden">
            <div
              className={`h-full rounded-full ${style.bar} transition-all`}
              style={{ width: `${r.score}%` }}
            />
          </div>

          {r.summary && (
            <p className="mt-2.5 text-[12px] italic text-slate-400">
              “{r.summary}”
            </p>
          )}

          {Object.keys(r.categories || {}).length > 0 && (
            <div className="mt-3 grid grid-cols-2 sm:grid-cols-3 gap-x-4 gap-y-2">
              {Object.entries(r.categories).map(([name, val]) => {
                const v = Math.max(0, Math.min(100, val));
                const cls =
                  v >= 50
                    ? "bg-rose-500"
                    : v >= 25
                      ? "bg-amber-500"
                      : "bg-emerald-500";
                return (
                  <div key={name}>
                    <div className="flex items-center justify-between text-[11px] text-slate-500">
                      <span className="capitalize">{name}</span>
                      <span>{v}</span>
                    </div>
                    <div className="mt-1 h-1 rounded-full bg-white/5 overflow-hidden">
                      <div
                        className={`h-full rounded-full ${cls} transition-all`}
                        style={{ width: `${v}%` }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          )}

          {r.findings.length === 0 ? (
            <p className="mt-2.5 text-[12px] text-emerald-300">
              No spam triggers found — this script reads like a normal
              professional email.
            </p>
          ) : (
            <>
              <p className="mt-2.5 text-[11.5px] text-slate-500">
                What could trigger a spam filter:
              </p>
              <ul className="mt-1.5 space-y-1.5">
                {r.findings.map((f: SpamFinding) => (
                  <li key={f.rule} className="text-[12px] text-slate-300">
                    <div className="flex items-start gap-2">
                      <span
                        className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${SPAM_SEVERITY_DOT[f.severity] || SPAM_SEVERITY_DOT.low}`}
                      />
                      <span>
                        {f.message}
                        {f.count > 1 && (
                          <span className="text-slate-500"> ({f.count}x)</span>
                        )}
                        {f.category && (
                          <span className="ml-1.5 rounded bg-white/[0.06] px-1.5 py-0.5 text-[10px] text-slate-500 capitalize">
                            {f.category}
                          </span>
                        )}
                      </span>
                    </div>
                    {f.fix && (
                      <p className="ml-3.5 mt-0.5 pl-1 text-[11.5px] text-slate-500">
                        Fix: {f.fix}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
              <button
                onClick={() => improve.mutate()}
                disabled={improve.isPending}
                className="mt-3 flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-[12.5px] font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                <Wand2 className="w-3.5 h-3.5" />
                {improve.isPending ? "Fixing…" : "Fix in one click"}
              </button>
              <p className="mt-1.5 text-[11px] text-slate-500">
                The improved script replaces the fields above — review it
                before scheduling.
              </p>
            </>
          )}

          {fixed && (
            <p className="mt-2 rounded-lg border border-emerald-500/25 bg-emerald-500/10 px-3 py-2 text-[11.5px] text-emerald-300">
              {fixed}
            </p>
          )}

          <p className="mt-2 text-[11px] text-slate-600">
            {r.method === "ai"
              ? "AI deliverability analysis + our content rules."
              : "Rules-only analysis (AI unavailable right now)."}{" "}
            Estimated by us, not Gmail's real filter — a guide, not a
            guarantee.
          </p>
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// One follow-up rung editor
// ---------------------------------------------------------------------------

function FollowupEditor({
  label, on, setOn, days, setDays, subject, setSubject, body, setBody, input,
}: {
  label: string;
  on: boolean;
  setOn: (v: boolean) => void;
  days: number;
  setDays: (v: number) => void;
  subject: string;
  setSubject: (v: string) => void;
  body: string;
  setBody: (v: string) => void;
  input: string;
}) {
  return (
    <div className={`rounded-lg border px-3 py-2.5 ${on ? "border-indigo-500/20 bg-white/[0.02]" : "border-white/5"}`}>
      <div className="flex items-center gap-2.5">
        <label className="flex items-center gap-2 text-[12.5px] text-slate-300 cursor-pointer">
          <input
            type="checkbox"
            checked={on}
            onChange={(e) => setOn(e.target.checked)}
            className="accent-indigo-500 w-3.5 h-3.5"
          />
          {label}
        </label>
        {on && (
          <span className="flex items-center gap-1.5 text-[12px] text-slate-400">
            after
            <input aria-label={`${label} delay in days`}
              type="number"
              min={1}
              max={30}
              value={days}
              onChange={(e) => setDays(Number(e.target.value) || 3)}
              className="w-16 bg-white/[0.04] border border-white/5 rounded px-2 py-1 text-[12px] text-slate-300 outline-none focus:ring-2 focus:ring-indigo-500/40"
            />
            days
          </span>
        )}
      </div>
      {on && !isIntegerWithin(days, 1, 30) && <p role="alert" className="mt-2 text-[12px] text-rose-400">Choose a whole number of days from 1 to 30.</p>}
      {on && (
        <details className="mt-2.5">
          <summary className="cursor-pointer text-[12px] text-slate-400">Optional direction for AI</summary>
          <div className="mt-2 space-y-2">
          <input aria-label={`${label} optional subject direction`}
            className={input}
            value={subject}
            onChange={(e) => setSubject(e.target.value)}
            placeholder="Optional subject direction"
          />
          <textarea aria-label={`${label} optional focus or offer`}
            className={`${input} h-20 resize-y`}
            value={body}
            onChange={(e) => setBody(e.target.value)}
            placeholder="Optional focus or offer for this follow-up"
          />
          </div>
        </details>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// The builder
// ---------------------------------------------------------------------------

function CampaignBuilder({
  sendingPaused,
  sendingAllowed,
  onDone,
  onCancel,
}: {
  sendingPaused: boolean;
  sendingAllowed: boolean;
  onDone: (ok: boolean, text: string) => void;
  onCancel: () => void;
}) {
  const [step, setStep] = useState(1);
  const [name, setName] = useState("");
  const [accountId, setAccountId] = useState<number | null>(null);
  // Extra sending accounts beyond the primary (Phase E5): the scheduler
  // spreads sends across all of them, so daily volume scales with N.
  const [extraIds, setExtraIds] = useState<number[]>([]);
  const [aiPersonalize, setAiPersonalize] = useState(false);
  const [aiCompose, setAiCompose] = useState(true);
  const [aiSignature, setAiSignature] = useState("");
  const [senderProfile, setSenderProfile] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [folder, setFolder] = useState("*");
  const [audienceSource, setAudienceSource] = useState<"leads" | "own_list">("leads");
  const [ownEmailsText, setOwnEmailsText] = useState("");
  const [importedEmails, setImportedEmails] = useState<string[]>([]);
  const [importedFile, setImportedFile] = useState("");
  const [importError, setImportError] = useState("");
  const [importing, setImporting] = useState(false);
  const [quantity, setQuantity] = useState(50);
  const [recommendation, setRecommendation] = useState("contact_now");
  const [startAt, setStartAt] = useState(defaultStart());
  const [dailyLimit, setDailyLimit] = useState(30);
  const [delayMin, setDelayMin] = useState(180);
  const [delayMax, setDelayMax] = useState(420);
  // Follow-up ladder (Phase E4): two optional rungs, day 3 and day 7 by
  // default. Each is cancelled the moment the lead replies.
  const [fu1On, setFu1On] = useState(false);
  const [fu1Days, setFu1Days] = useState(3);
  const [fu1Subject, setFu1Subject] = useState("");
  const [fu1Body, setFu1Body] = useState("");
  const [fu2On, setFu2On] = useState(false);
  const [fu2Days, setFu2Days] = useState(7);
  const [fu2Subject, setFu2Subject] = useState("");
  const [fu2Body, setFu2Body] = useState("");
  // Spam check: send the current draft to your own inbox before scheduling.
  const [testEmail, setTestEmail] = useState("");
  const [testResult, setTestResult] = useState<{ ok: boolean; text: string } | null>(null);
  const [error, setError] = useState("");

  const accounts = useQuery({ queryKey: ["email-accounts"], queryFn: () => api.emailAccounts() });
  const folders = useQuery({ queryKey: ["folders"], queryFn: () => api.listFolders() });

  const connected: EmailAccount[] = accounts.isSuccess ? (accounts.data || []).filter(canSendFromAccount) : [];
  const missingSendPermission = (accounts.data || []).filter((account) => account.provider === "google" && account.status === "connected" && !canSendFromAccount(account));
  const connectedIds = new Set(connected.map((account) => account.id));
  const selectedAccountIsConnected = accountId !== null && connectedIds.has(accountId);

  // Server excludes both queued and sent recipients before previewing.
  const pool = useQuery({
    queryKey: ["campaign-available", folder, recommendation, quantity],
    queryFn: () => api.campaignAvailableLeads({ count: quantity, folder, recommendation }),
    enabled: audienceSource === "leads" && connected.length > 0 && quantity >= 1 && Number.isInteger(quantity),
  });
  const poolEmails = pool.data?.emails || [];
  const ownEmails = Array.from(new Set([
    ...(ownEmailsText.match(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi) || []),
    ...importedEmails,
  ].map((email) => email.toLowerCase())));
  const audienceReady = audienceSource === "own_list"
    ? ownEmails.length >= 1 && !importing
    : poolEmails.length === quantity && !pool.isFetching && !pool.isError;

  const create = useMutation({
    mutationFn: () => {
      if (!sendingAllowed || !selectedAccountIsConnected) throw new Error("Sending availability and a sending-capable account are required.");
      const followups: FollowupInput[] = [];
      if (fu1On) {
        followups.push({ after_days: fu1Days, subject: fu1Subject, body: fu1Body });
      }
      if (fu1On && fu2On) {
        followups.push({ after_days: fu2Days, subject: fu2Subject, body: fu2Body });
      }
      return api.createCampaign({
        name: name.trim(),
        account_id: accountId!,
        account_ids: extraIds.filter((id) => id !== accountId && connectedIds.has(id)),
        subject,
        body,
        audience_source: audienceSource,
        ...(audienceSource === "own_list"
          ? { emails: ownEmails }
          : { audience_count: quantity, audience_folder: folder,
              audience_recommendation: recommendation }),
        start_at: new Date(startAt).toISOString(),
        daily_limit: dailyLimit,
        delay_min_s: delayMin,
        delay_max_s: delayMax,
        followups,
        ai_personalize: aiPersonalize,
        ai_compose: aiCompose,
        ai_signature: aiSignature,
        sender_profile: senderProfile,
      });
    },
    onSuccess: (r) => {
      const skipped =
        r.excluded > 0 ? ` (${r.excluded} lead(s) skipped — already emailed)` : "";
      onDone(true, `Campaign "${r.campaign.name}" scheduled with ${r.campaign.pending} emails for ${fmtLocal(r.campaign.start_at)}${skipped}.`);
    },
    onError: (e) =>
      setError(e instanceof Error ? e.message : "Could not create campaign"),
  });

  const testSend = useMutation({
    mutationFn: () => {
      if (!sendingAllowed || !selectedAccountIsConnected) throw new Error("Sending availability and a sending-capable account are required.");
      return api.campaignTestSend({
        account_id: accountId!,
        to_email: testEmail.trim(),
        subject,
        body,
      });
    },
    onSuccess: (r) =>
      setTestResult({
        ok: true,
        text: r.sent ? `Sent to ${r.to} — check that inbox (and its spam folder).` : "Sending is in dry-run mode. No test email was sent.",
      }),
    onError: (e) =>
      setTestResult({
        ok: false,
        text: e instanceof Error ? e.message : "Test send failed — is the backend reachable?",
      }),
  });

  const startValid = !!startAt && !Number.isNaN(new Date(startAt).getTime());
  const timingValid = isIntegerWithin(dailyLimit, 1, 200) &&
    isIntegerWithin(delayMin, 20, 3600) && isIntegerWithin(delayMax, 20, 7200) &&
    delayMax >= delayMin;
  const followupsValid =
    (!fu1On || isIntegerWithin(fu1Days, 1, 30)) &&
    (!fu1On || !fu2On || isIntegerWithin(fu2Days, 1, 30));
  const canCreate =
    name.trim() && selectedAccountIsConnected && subject.trim() && body.trim() &&
    (!aiCompose || aiSignature.trim()) &&
    (audienceSource !== "own_list" || !aiCompose || senderProfile.trim()) &&
    audienceReady && startValid && timingValid && followupsValid;

  const emailOk = /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(testEmail.trim());
  const canTest = sendingAllowed && selectedAccountIsConnected && subject.trim() !== "" && body.trim() !== "" && emailOk;
  const audienceValid = (audienceSource === "own_list" ||
    (quantity >= 1 && Number.isInteger(quantity))) &&
    audienceReady && startValid && timingValid;
  const canContinue = step === 1 ? !!name.trim()
    : step === 3 ? !!(subject.trim() && body.trim() && (!aiCompose || aiSignature.trim()) &&
      (audienceSource !== "own_list" || !aiCompose || senderProfile.trim()))
    : step === 4 ? !!followupsValid
    : step === 5 ? !!audienceValid : true;
  const steps = ["Name", "Mode", "Message", "Follow-ups", "Audience & timing", "Sending accounts"];

  const input = INPUT;

  return (
    <div className="campaign-builder mt-5 rounded-xl border border-indigo-500/20 bg-white/[0.02] p-4 sm:p-5">
      <div className="flex items-center justify-between">
        <h2 className="text-[15px] font-semibold text-white">New campaign</h2>
        <button onClick={onCancel} aria-label="Close campaign setup" className="text-slate-400 hover:text-slate-200">
          <X className="w-4 h-4" />
        </button>
      </div>

      {accounts.isSuccess && missingSendPermission.length > 0 && <p role="alert" className="mt-4 text-[13px] text-amber-300">{missingSendPermission.map((account) => account.email).join(", ")} lacks Gmail sending permission. Reconnect in Settings to use it for campaigns or test emails.</p>}

      {accounts.isPending ? (
        <p role="status" className="mt-4 text-[13px] text-slate-400">Loading sending accounts…</p>
      ) : accounts.isError ? (
        <p role="alert" className="mt-4 text-[13px] text-rose-300">Sending accounts could not be loaded. <button type="button" className="min-h-11 underline" onClick={() => void accounts.refetch()}>Try again</button></p>
      ) : connected.length === 0 ? (
        <div className="mt-4 flex items-start gap-2.5 rounded-lg border border-amber-500/20 bg-amber-500/10 px-4 py-3 text-[12.5px] text-amber-300">
          <Info className="w-4 h-4 shrink-0 mt-0.5" />
          <p>No connected sending account. Connect Gmail or SMTP in Settings first.</p>
        </div>
      ) : (
        <>
          <div className="mt-4 grid grid-cols-3 gap-2 sm:grid-cols-6" aria-label="Campaign setup steps">
            {steps.map((label, index) => <button key={label} type="button" onClick={() => { setStep(index + 1); setError(""); }}
              aria-current={step === index + 1 ? "step" : undefined}
              className={`min-h-11 rounded-lg border px-2 py-1.5 text-center text-[11px] font-medium ${step === index + 1 ? "border-indigo-400 bg-indigo-500/15 text-white" : "border-white/10 text-slate-400 hover:bg-white/5"}`}>
              <span className="block text-[10px] opacity-70">Step {index + 1}</span>{label}
            </button>)}
          </div>
          <div className="campaign-builder-progress"><progress value={step} max={steps.length} aria-label="Current campaign setup step" /><p>Step {step} of {steps.length}. Revisit any step without losing your answers.</p></div>
          <div className="mt-4 grid grid-cols-1 sm:grid-cols-2 gap-3">
            {step === 1 && (
            <div>
              <label className="text-[12px] text-slate-400">Campaign name</label>
              <input aria-label="Campaign name"
                className={`${input} mt-1`}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="Q3 GC outreach"
              />
            </div>
            )}
            {step === 6 && (
            <div>
              <label className="text-[12px] text-slate-400">Primary sending account</label>
              <select aria-label="Primary sending account"
                className={`${input} mt-1`}
                value={accountId ?? ""}
                onChange={(e) => {
                  const id = Number(e.target.value) || null;
                  setAccountId(id);
                  // The primary can never also be an extra.
                  if (id !== null) setExtraIds((prev) => prev.filter((x) => x !== id));
                }}
              >
                <option value="">Select account…</option>
                {connected.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.email}
                  </option>
                ))}
              </select>
              {accountId && connected.length > 1 && (
                <div className="mt-2 space-y-1.5">
                  <p className="text-[11.5px] text-slate-500">
                    Also send from (optional, max 4) — sends spread across all
                    accounts, each keeps its own daily limit:
                  </p>
                  {connected
                    .filter((a) => a.id !== accountId)
                    .map((a) => (
                      <label
                        key={a.id}
                        className="flex items-center gap-2 text-[12.5px] text-slate-300 cursor-pointer"
                      >
                        <input
                          type="checkbox"
                          className="accent-indigo-500 w-3.5 h-3.5"
                          checked={extraIds.includes(a.id)}
                          onChange={(e) =>
                            setExtraIds((prev) =>
                              e.target.checked
                                ? prev.filter((id) => connectedIds.has(id)).length >= 4
                                  ? prev
                                  : [...prev, a.id]
                                : prev.filter((x) => x !== a.id),
                            )
                          }
                        />
                        {a.email}
                      </label>
                    ))}
                </div>
              )}
            </div>
            )}
          </div>

          {step === 2 && <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <button type="button" aria-pressed={aiCompose} onClick={() => setAiCompose(true)}
              className={`min-h-24 rounded-lg border p-4 text-left ${aiCompose ? "border-indigo-400 bg-indigo-500/15" : "border-white/10 hover:bg-white/5"}`}>
              <strong className="block text-sm text-white">Research-based outreach</strong>
              <span className="mt-1 block text-xs text-slate-300">One researched message per lead. Your sign-off stays fixed.</span>
            </button>
            <button type="button" aria-pressed={!aiCompose} onClick={() => setAiCompose(false)}
              className={`min-h-24 rounded-lg border p-4 text-left ${!aiCompose ? "border-indigo-400 bg-indigo-500/15" : "border-white/10 hover:bg-white/5"}`}>
              <strong className="block text-sm text-white">Use my email script</strong>
              <span className="mt-1 block text-xs text-slate-300">Write the subject and message yourself with optional lead variables.</span>
            </button>
          </div>}

          {step === 3 && <>
          <div className="mt-3">
            <label className="text-[12px] text-slate-400">{aiCompose ? "Campaign goal / subject direction" : "Subject"}</label>
            <input aria-label={aiCompose ? "Campaign goal / subject direction" : "Subject"}
              className={`${input} mt-1`}
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              placeholder={aiCompose ? "e.g. Introduce our estimating service" : "Estimating for {{company_name}}"}
            />
          </div>

          <div className="mt-3">
            <label className="text-[12px] text-slate-400">{aiCompose ? "Your offer and instructions for AI" : "Email script"}</label>
            <textarea aria-label={aiCompose ? "Your offer and instructions for AI" : "Email script"}
              className={`${input} mt-1 h-32 resize-y`}
              value={body}
              onChange={(e) => setBody(e.target.value)}
              placeholder={aiCompose ? "Describe your service, facts about your business and the reply you want." : "Hi {{first_name}},\n\nSaw {{company_name}} in {{location}}…"}
            />
            {!aiCompose && <><div className="mt-1.5 flex flex-wrap gap-1.5">
              {TEMPLATE_VARS.map((v) => (
                <code
                  key={v}
                  className="rounded bg-white/[0.05] px-1.5 py-0.5 text-[11px] text-slate-400"
                >
                  {v}
                </code>
              ))}
            </div>
            <p className="mt-1.5 text-[11.5px] text-slate-500">
              Variables fill from the lead's researched dossier. Missing facts
              render blank — nothing is ever invented.
            </p>
            <label className="mt-2.5 flex items-start gap-2 text-[12.5px] text-slate-300 cursor-pointer">
              <input
                type="checkbox"
                className="accent-indigo-500 w-3.5 h-3.5 mt-0.5"
                checked={aiPersonalize}
                onChange={(e) => setAiPersonalize(e.target.checked)}
              />
              <span>
                <span className="font-medium">AI opening line</span>{" "}
                <span className="text-slate-500">
                  — each first email opens "Hi [name]," (person or company),
                  then personalized sentences from the lead's
                  VERIFIED dossier facts (news, projects, events with
                  sources), then your script below. Nothing is invented, no
                  "Hi" needed in your script (it's removed automatically),
                  and no AI-style dashes — plain professional text only. No
                  verified facts? The plain script goes out.
                </span>
              </span>
            </label>
            </>}
            {aiCompose && <label className="mt-3 block text-[12px] text-slate-300">Text after Best regards,
              <textarea className={`${input} mt-1 h-24 resize-y`} maxLength={2000} value={aiSignature} onChange={(e) => setAiSignature(e.target.value)} placeholder={"Your name\nCompany\nContact details"} />
              <span className="mt-1 block text-[11.5px] text-slate-500">This exact text is added to every prepared email in this campaign.</span>
            </label>}
            {aiCompose && <label className="mt-3 block text-[12px] text-slate-300">About your company
              <textarea className={`${input} mt-1 h-28 resize-y`} maxLength={4000}
                value={senderProfile} onChange={(e) => setSenderProfile(e.target.value)}
                placeholder="What your company does, who you help, your real strengths and proof, and what you want to offer." />
              <span className="mt-1 block text-[11.5px] text-slate-500">AI combines this with each recipient's research. Required for your own list.</span>
            </label>}
            {!aiCompose && <label className="mt-3 block text-[12px] text-slate-300">Follow-up sign-off (optional)
              <textarea className={`${input} mt-1 h-24 resize-y`} maxLength={2000} value={aiSignature} onChange={(e) => setAiSignature(e.target.value)} placeholder="Your name, title and company" />
              <span className="mt-1 block text-[11.5px] text-slate-500">Follow-ups are also prepared in this mode. Leave blank to use the sign-off in your email script.</span>
            </label>}
          </div>

          {/* Spam risk — live score + the mistakes + the one-click fix. */}
          {!aiCompose && <div className="mt-3">
            <SpamPanel
              subject={subject}
              body={body}
              onApply={(s, b) => {
                setSubject(s);
                setBody(b);
              }}
            />
          </div>}

          </>}

          {/* Follow-up ladder (Phase E4) — stops automatically on a reply. */}
          {step === 4 && (
          <div className="mt-4 rounded-lg border border-white/5 bg-white/[0.02] p-3.5">
            <p className="text-[12px] font-semibold text-slate-300">
              Follow-ups (optional)
            </p>
            <p className="mt-1 text-[11.5px] text-slate-500">
              Add up to two follow-ups. Each delay starts after the previous email is sent. Replies stop the sequence.
            </p>
            <div className="mt-3 space-y-3">
              <FollowupEditor
                label="Follow-up 1"
                on={fu1On} setOn={setFu1On}
                days={fu1Days} setDays={setFu1Days}
                subject={fu1Subject} setSubject={setFu1Subject}
                body={fu1Body} setBody={setFu1Body}
                input={input}
              />
              {fu1On && (
                <FollowupEditor
                  label="Follow-up 2"
                  on={fu2On} setOn={setFu2On}
                  days={fu2Days} setDays={setFu2Days}
                  subject={fu2Subject} setSubject={setFu2Subject}
                  body={fu2Body} setBody={setFu2Body}
                  input={input}
                />
              )}
            </div>
          </div>
          )}

          {step === 5 && <>
          <div className="mt-3 grid gap-2 sm:grid-cols-2" role="group" aria-label="Choose recipient source">
            <button type="button" aria-pressed={audienceSource === "leads"}
              onClick={() => setAudienceSource("leads")}
              className={`min-h-16 rounded-lg border p-3 text-left text-sm ${audienceSource === "leads" ? "border-indigo-400 bg-indigo-500/15 text-white" : "border-white/10 text-slate-300 hover:bg-white/5"}`}>
              Unused leads in Companies
            </button>
            <button type="button" aria-pressed={audienceSource === "own_list"}
              onClick={() => setAudienceSource("own_list")}
              className={`min-h-16 rounded-lg border p-3 text-left text-sm ${audienceSource === "own_list" ? "border-indigo-400 bg-indigo-500/15 text-white" : "border-white/10 text-slate-300 hover:bg-white/5"}`}>
              My own email list
            </button>
          </div>
          {audienceSource === "own_list" && <div className="mt-3 rounded-lg border border-white/10 bg-white/[0.03] p-3.5">
            <label className="block text-[12px] text-slate-300" htmlFor="campaign-own-emails">Paste email addresses</label>
            <textarea id="campaign-own-emails" className={`${input} mt-1 h-36 resize-y`}
              value={ownEmailsText} onChange={(e) => setOwnEmailsText(e.target.value)}
              placeholder={"name@company.com\nanother@company.com"} />
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
              <span>{ownEmails.length} unique addresses found{importedFile ? ` · ${importedFile} imported` : ""}</span>
              <label className="cursor-pointer rounded-lg border border-white/15 px-3 py-2 text-slate-200 hover:bg-white/5">
                {importing ? "Importing…" : "Import file"}
                <input type="file" accept=".csv,.tsv,.txt,.xlsx,.xls,.pdf,.docx,.ods,.html,.rtf" className="sr-only" disabled={importing}
                  onChange={async (event) => {
                    const file = event.target.files?.[0];
                    event.target.value = "";
                    if (!file) return;
                    setImporting(true);
                    setImportError("");
                    try {
                      const result = await api.importCampaignEmails(file);
                      setImportedEmails(result.emails);
                      setImportedFile(file.name);
                    } catch (error) {
                      setImportError(error instanceof ApiError ? error.message : "Could not import this file.");
                    } finally {
                      setImporting(false);
                    }
                  }} />
              </label>
            </div>
            {importedFile && <button type="button" onClick={() => { setImportedEmails([]); setImportedFile(""); }} className="mt-2 text-xs text-slate-300 underline">Remove imported file</button>}
            {importError && <p role="alert" className="mt-2 text-xs text-rose-300">{importError}</p>}
            <p className="mt-2 text-xs text-slate-500">CSV, Excel, PDF, Word and text files. Text-based PDFs are supported.</p>
            <p className="mt-2 text-xs text-slate-500">Repeated, already sent, bounced and opted-out addresses are excluded. A domain mail-route check cannot confirm an individual inbox; delivery can still fail.</p>
          </div>}
          {audienceSource === "leads" && <>
          <div className="mt-3 grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="text-[12px] text-slate-400">Choose leads from</label>
              <select aria-label="Choose leads from"
                className={`${input} mt-1`}
                value={folder}
                onChange={(e) => setFolder(e.target.value)}
              >
                <option value="*">All unused leads</option>
                {(folders.data?.folders || []).map((f) => (
                  <option key={f.name} value={f.name}>
                    Folder: {f.name} ({f.count} total)
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="text-[12px] text-slate-400">How many emails?</label>
              <input aria-label="How many emails?" type="number" min={1} step={1} className={`${input} mt-1`} value={quantity} onChange={(e) => setQuantity(Number(e.target.value))} />
            </div>
            <div>
              <label className="text-[12px] text-slate-400">Lead quality</label>
              <select aria-label="Lead quality"
                className={`${input} mt-1`}
                value={recommendation}
                onChange={(e) => setRecommendation(e.target.value)}
              >
                <option value="">Any</option>
                <option value="contact_now">Contact now</option>
                <option value="nurture">Nurture</option>
              </select>
            </div>
          </div>
          </>}

          <div className="mt-2 rounded-lg bg-white/[0.03] border border-white/5 px-3.5 py-2.5 text-[12.5px] text-slate-400">
            {audienceSource === "own_list" ? (
              <span className="text-slate-200 font-semibold">{ownEmails.length} unique addresses to check and research before sending.</span>
            ) : quantity < 1 || !Number.isInteger(quantity) ? (
              "Choose a whole number of at least 1."
            ) : pool.isFetching ? (
              "Checking unused leads…"
            ) : pool.isError ? (
              <span role="alert">Could not check unused leads. <button type="button" className="min-h-11 underline" onClick={() => void pool.refetch()}>Try again</button></span>
            ) : (
              <>
                <span className="text-slate-200 font-semibold">{poolEmails.length} of {quantity}</span>{" "}
                unused leads ready to reserve for this campaign.
                {poolEmails.length < quantity && <span className="block text-amber-300">Choose fewer emails or another folder/filter.</span>}
                {poolEmails.length > 0 && (
                  <span className="text-slate-500">
                    {" "}Example: {poolEmails.slice(0, 3).join(", ")}{poolEmails.length > 3 && "…"}
                  </span>
                )}
              </>
            )}
          </div>

          <div className="mt-3 grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label className="text-[12px] text-slate-400">Start (your local time)</label>
              <input aria-label="Start (your local time)"
                type="datetime-local"
                className={`${input} mt-1`}
                value={startAt}
                onChange={(e) => setStartAt(e.target.value)}
              />
            </div>
            <div>
              <label className="text-[12px] text-slate-400">Daily limit (per sending account)</label>
              <input aria-label="Daily limit (per sending account)"
                type="number"
                min={1}
                max={200}
                className={`${input} mt-1`}
                value={dailyLimit}
                onChange={(e) => setDailyLimit(Number(e.target.value) || 30)}
              />
            </div>
          </div>
          <DelayFields min={delayMin} max={delayMax} setMin={setDelayMin} setMax={setDelayMax} />
          </>}

          {step === 6 && <div className="mt-4 rounded-lg border border-white/10 bg-white/[0.03] p-4 text-xs text-slate-300">
            <h3 className="text-sm font-semibold text-white">Review before scheduling</h3>
            <p className="mt-2">Campaign: <strong className="text-white">{name || "—"}</strong></p>
            <p className="mt-1">Mode: {aiCompose ? "Research-based outreach" : "Your email script"}</p>
            <p className="mt-1">Recipients: {audienceSource === "own_list" ? `${ownEmails.length} from your own list` : `${quantity} from ${folder === "*" ? "all unused leads" : folder}`}</p>
            <p className="mt-1">Start: {startAt ? startAt.replace("T", " ") : "—"} · {dailyLimit} per account daily</p>
            <p className="mt-1">Follow-ups: {[fu1On, fu1On && fu2On].filter(Boolean).length}</p>
            {!name.trim() && <p className="mt-2 text-amber-300">Add a campaign name in Step 1.</p>}
            {(!subject.trim() || !body.trim() || (aiCompose && !aiSignature.trim())) &&
              <p className="mt-2 text-amber-300">Complete the message{aiCompose ? " and sign-off" : ""} in Step 3.</p>}
            {audienceSource === "own_list" && aiCompose && !senderProfile.trim() &&
              <p className="mt-2 text-amber-300">Describe your company in Step 3 so AI can tailor each message.</p>}
            {!followupsValid && <p className="mt-2 text-amber-300">Complete the enabled follow-ups in Step 4.</p>}
            {!audienceValid && <p className="mt-2 text-amber-300">Review Audience & timing: enough unused leads and valid sending limits are required.</p>}
            {!accountId && <p className="mt-2 text-amber-300">Choose a sending account above.</p>}
          </div>}

          {step === 6 && <>
          {/* Spam check — send the draft to your own inbox before scheduling. */}
          {!aiCompose && <div className="mt-3 rounded-lg border border-white/5 bg-white/[0.02] p-3.5">
            <p className="text-[12px] font-semibold text-slate-300">
              Inbox spam check (optional)
            </p>
            <p className="mt-1 text-[11.5px] text-slate-500">
              Send this draft to your own email and see where it lands —
              variables fill with a sample lead so you see the real email.
              Nothing is created or counted.
            </p>
            <div className="mt-2.5 flex flex-col gap-2 sm:flex-row">
              <input aria-label="Test recipient email"
                type="email"
                className={input}
                value={testEmail}
                onChange={(e) => {
                  setTestEmail(e.target.value);
                  setTestResult(null);
                }}
                placeholder="you@example.com"
              />
              <button
                onClick={() => testSend.mutate()}
                disabled={!canTest || testSend.isPending}
                className="min-h-10 w-full shrink-0 rounded-lg border border-white/10 px-4 text-[12.5px] font-semibold text-slate-200 hover:bg-white/[0.06] disabled:opacity-50 sm:w-auto"
              >
                {testSend.isPending ? "Sending…" : "Send test"}
              </button>
            </div>
            {testResult && (
              <p
                className={`mt-2 text-[12px] ${
                  testResult.ok ? "text-emerald-400" : "text-rose-400"
                }`}
              >
                {testResult.text}
              </p>
            )}
          </div>}
          </>}

          {error && (
            <p className="mt-3 rounded-lg border border-rose-500/25 bg-rose-500/10 px-3.5 py-2.5 text-[12.5px] text-rose-300">
              {error}
            </p>
          )}

          <div className="mt-4 flex flex-col gap-2 sm:flex-row sm:justify-end">
            <button
              onClick={onCancel}
              className="min-h-10 w-full rounded-lg border border-white/5 px-4 py-2 text-[13px] text-slate-400 hover:bg-white/[0.04] sm:w-auto"
            >
              Cancel
            </button>
            {step > 1 && <button type="button" onClick={() => { setStep((value) => value - 1); setError(""); }}
              className="min-h-10 w-full rounded-lg border border-white/10 px-4 py-2 text-[13px] text-slate-200 hover:bg-white/5 sm:w-auto">Back</button>}
            {step < 6 && <button type="button" onClick={() => { setStep((value) => value + 1); setError(""); }} disabled={!canContinue}
              className="min-h-10 w-full rounded-lg bg-indigo-600 px-4 py-2 text-[13px] font-semibold text-white hover:bg-indigo-500 disabled:opacity-50 sm:w-auto">Continue</button>}
            {step === 6 && (
            <button
              onClick={() => create.mutate()}
              disabled={!sendingAllowed || !canCreate || create.isPending}
              className="min-h-10 w-full rounded-lg bg-indigo-600 px-4 py-2 text-[13px] font-semibold text-white hover:bg-indigo-500 disabled:opacity-50 sm:w-auto"
            >
              {create.isPending ? "Scheduling…" : "Schedule campaign"}
            </button>
            )}
          </div>
          {!sendingAllowed && step === 6 && <p role="status" className="mt-2 text-right text-xs text-amber-300">{sendingPaused ? "You can review this draft, but scheduling and test sends are paused." : "You can review this draft. Scheduling and test sends are unavailable until sending availability is confirmed."}</p>}
        </>
      )}
    </div>
  );
}
