import { DialogSurface } from "../components/DialogSurface";
import { SendingPolicyNotice, useSendingPolicy } from "../components/SendingPolicyStatus";
import "../styles/outreach.css";
import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Mail,
  Star,
  Paperclip,
  Search,
  ChevronLeft,
  ChevronRight,
  Trash2,
  Archive,
  Reply,
  Forward,
  Send,
  Download,
  X,
  MailOpen,
  ChevronDown,
  Inbox as InboxIcon,
  FileSpreadsheet,
} from "lucide-react";
import { ApiError, api, googleAuthorizeUrl } from "../api/client";
import { CopyButton } from "../components/CopyButton";
import { PageHeader } from "../components/PageHeader";
import { replyRecipient } from "../lib/mailCompose";
import type { EmailAccount, GmailMessage, GmailMessagePage } from "../types";

const INPUT =
  "w-full bg-white/[0.04] border border-white/5 rounded-lg px-3.5 py-2.5 text-[13px] text-slate-300 placeholder:text-slate-500 outline-none focus:ring-2 focus:ring-indigo-500/40";

const FOLDERS = [
  { key: "inbox", label: "Inbox", icon: InboxIcon },
  { key: "sent", label: "Sent", icon: Send },
  { key: "starred", label: "Starred", icon: Star },
  { key: "trash", label: "Trash", icon: Trash2 },
];

const YEARS: number[] = [];
for (let y = new Date().getFullYear() + 1; y >= 2004; y--) YEARS.push(y);

/** RFC-2822 Date header → local short form; raw text when unparseable. */
function fmtDate(raw: string): string {
  if (!raw) return "";
  const d = new Date(raw);
  if (Number.isNaN(d.getTime())) return raw;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) +
    " " + d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

/** "Jane <jane@acme.com>" → "Jane" (or the bare address). */
function displayAddress(value: string): string {
  const m = /^(.*?)\s*<([^>]+)>\s*$/.exec(value.trim());
  return m ? (m[1].replace(/^"|"$/g, "") || m[2]) : value.trim();
}

/** Every bare address inside a raw header string, comma-joined — what the
 * copy buttons copy ("Jane <jane@a.com>, Bob <bob@b.com>" →
 * "jane@a.com, bob@b.com"). Falls back to the raw string when there is
 * no recognizable address. */
function bareAddresses(header: string): string {
  if (!header) return "";
  const found = header.match(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g);
  return found ? found.join(", ") : header.trim();
}

function fmtSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

/** What a Reply pre-fills — the threading headers make it land in the
 * recipient's (and this) thread properly. */
interface ComposeDraft {
  account_id: number;
  account_email: string;
  to: string;
  cc: string;
  bcc: string;
  subject: string;
  body: string;
  in_reply_to: string;
  references: string;
  mode: "new" | "reply" | "forward";
}

function emptyDraft(account_id: number, account_email: string): ComposeDraft {
  return {
    account_id, account_email,
    to: "", cc: "", bcc: "", subject: "", body: "",
    in_reply_to: "", references: "", mode: "new",
  };
}

export default function EmailInbox() {
  const queryClient = useQueryClient();
  const [banner, setBanner] = useState<{ ok: boolean; text: string } | null>(null);
  const [accountId, setAccountId] = useState<number | null>(null);
  const [folder, setFolder] = useState("inbox");
  const [searchInput, setSearchInput] = useState("");
  const [searchQ, setSearchQ] = useState("");
  // Page-token history: [current] grows "Older", shrinks "Newer".
  const [tokens, setTokens] = useState<string[]>([""]);
  const pageToken = tokens[tokens.length - 1];
  const [openId, setOpenId] = useState<string | null>(null);
  const [draft, setDraft] = useState<ComposeDraft | null>(null);
  const [showCc, setShowCc] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [exportSource, setExportSource] = useState<"sent" | "received">("sent");
  const [exportRange, setExportRange] = useState<"complete" | "year" | "custom">("complete");
  const [exportYear, setExportYear] = useState<number>(new Date().getFullYear());
  const [exportFrom, setExportFrom] = useState("");
  const [exportTo, setExportTo] = useState("");
  const listRef = useRef<HTMLDivElement>(null);

  // ---------------------------------------------------------------- accounts
  const accounts = useQuery({
    queryKey: ["email-accounts"],
    queryFn: () => api.emailAccounts(),
    select: (list: EmailAccount[]) => list.filter((item) => item.provider === "google"),
  });
  const gmailStatus = useQuery({
    queryKey: ["gmail-status"],
    queryFn: () => api.gmailStatus(),
  });
  // The admin kill-switch: browse/read/send can be disabled from the admin
  // panel — then this screen shows the address export only.
  const mode = useQuery({
    queryKey: ["gmail-mode"],
    queryFn: () => api.gmailMode(),
  });
  const inboxEnabled = mode.data?.inbox_enabled === true && !mode.isError;
  const sendingPolicy = useSendingPolicy();

  // Auto-select the first connected account once the list lands.
  useEffect(() => {
    if (accounts.data && !accounts.data.some((item) => item.id === accountId)) {
      const first = accounts.data.find((a) => a.status === "connected") ?? accounts.data[0];
      setAccountId(first?.id ?? null);
      setTokens([""]);
      setOpenId(null);
    }
  }, [accounts.data, accountId]);

  const account: EmailAccount | undefined = useMemo(
    () => accounts.data?.find((a) => a.id === accountId),
    [accounts.data, accountId],
  );
  const needsReconnect = account !== undefined && account.status !== "connected";
  const canRead = account?.status === "connected" && Boolean(account.scopes.includes("gmail.readonly"));
  const canModify = account?.status === "connected" && Boolean(account.scopes.includes("gmail.modify"));
  const canSend = account?.status === "connected" && Boolean(account.scopes.includes("gmail.send"));
  const draftAccount = accounts.data?.find((item) => item.id === draft?.account_id);
  const draftCanSend = inboxEnabled && sendingPolicy.allowed && draftAccount?.status === "connected" && draftAccount.scopes.includes("gmail.send");

  // Folder/search resets the token stack and closes the reading pane.
  function resetView() {
    setTokens([""]);
    setOpenId(null);
  }

  // ---------------------------------------------------------------- the list
  const page = useQuery({
    queryKey: ["gmail-messages", accountId, folder, searchQ, pageToken],
    queryFn: () =>
      api.gmailMessages({
        account_id: accountId!,
        folder,
        q: searchQ,
        page_token: pageToken,
      }),
    enabled: inboxEnabled && canRead && accountId !== null,
  });

  const message = useQuery({
    queryKey: ["gmail-message", accountId, openId],
    queryFn: () => api.gmailMessage(accountId!, openId!),
    enabled: inboxEnabled && canRead && accountId !== null && openId !== null,
  });

  useEffect(() => {
    const opened = message.data;
    if (!opened || openId === null) return;
    queryClient.setQueriesData<GmailMessagePage>({ queryKey: ["gmail-messages", accountId] }, (current) => current
      ? { ...current, messages: current.messages.map((item) => item.id === opened.id ? { ...item, unread: opened.unread } : item) }
      : current);
  }, [message.data, openId, accountId, queryClient]);

  function goOlder() {
    const next = page.data?.next_page_token;
    if (next) setTokens([...tokens, next]);
    listRef.current?.scrollTo({ top: 0 });
  }
  function goNewer() {
    if (tokens.length > 1) setTokens(tokens.slice(0, -1));
    listRef.current?.scrollTo({ top: 0 });
  }

  function refresh() {
    queryClient.invalidateQueries({ queryKey: ["gmail-messages"] });
    queryClient.invalidateQueries({ queryKey: ["gmail-message"] });
  }

  const modify = useMutation({
    mutationFn: (input: { message_id: string; add: string[]; remove: string[] }) =>
      api.gmailModify(input.message_id, {
        account_id: accountId!,
        add_labels: input.add,
        remove_labels: input.remove,
      }),
    onSuccess: () => refresh(),
    onError: (e) =>
      setBanner({
        ok: false,
        text: e instanceof ApiError ? e.message : "Gmail refused the change.",
      }),
  });

  const send = useMutation({
    mutationFn: (d: ComposeDraft) =>
      api.gmailSend({
        account_id: d.account_id,
        to: d.to,
        cc: d.cc,
        bcc: d.bcc,
        subject: d.subject,
        body: d.body,
        in_reply_to: d.in_reply_to,
        references: d.references,
      }),
    onSuccess: (r) => {
      setDraft(null);
      setBanner({ ok: true, text: r.sent ? `Sent to ${displayAddress(r.to)}.` : "Sending is in dry-run mode. No email was sent." });
      if (folder === "sent") refresh();
    },
    onError: (e) =>
      setBanner({
        ok: false,
        text: e instanceof ApiError ? e.message : "Gmail refused the send.",
      }),
  });

  const exportXlsx = useMutation({
    mutationFn: () =>
      api.gmailExportAddresses({
        account_id: accountId!,
        source: exportSource,
        year: exportRange === "year" ? exportYear : undefined,
        from_date: exportRange === "custom" ? exportFrom : undefined,
        to_date: exportRange === "custom" ? exportTo : undefined,
      }),
    onSuccess: () =>
      setBanner({ ok: true, text: "Address sheet downloaded." }),
    onError: (e) =>
      setBanner({
        ok: false,
        text: e instanceof ApiError ? e.message : "The export failed — try again.",
      }),
  });

  // ------------------------------------------------------------- compose prep
  function startReply(m: GmailMessage) {
    const h = m.headers;
    const refs = [h.references, h["message-id"]].filter(Boolean).join(" ");
    setDraft({
      account_id: accountId!, account_email: account!.email,
      to: replyRecipient(h),
      cc: "", bcc: "",
      subject: /^re:/i.test(h.subject) ? h.subject : `Re: ${h.subject}`,
      body: `\n\n---- On ${h.date || "(unknown date)"}, ${h.from || "sender"} wrote ----\n${m.text || m.snippet}`,
      in_reply_to: h["message-id"],
      references: refs,
      mode: "reply",
    });
    setShowCc(false);
  }

  function startForward(m: GmailMessage) {
    setDraft({
      account_id: accountId!, account_email: account!.email,
      to: "", cc: "", bcc: "",
      subject: /^fwd:/i.test(m.headers.subject) ? m.headers.subject : `Fwd: ${m.headers.subject}`,
      body: `\n\n---- Forwarded message ----\nFrom: ${m.headers.from}\nDate: ${m.headers.date}\nSubject: ${m.headers.subject}\n\n${m.text || m.snippet}`,
      in_reply_to: "", references: "",
      mode: "forward",
    });
    setShowCc(false);
  }

  // ================================================================= render
  if (accounts.isLoading) {
    return (
      <div className="workspace-page mail-workspace flex h-full flex-col">
        <PageHeader eyebrow="Outreach" title="Correspondence" subtitle="Loading your connected Gmail…" />
      </div>
    );
  }

  if (accounts.isError) {
    return <div className="workspace-page mail-workspace"><PageHeader title="Correspondence" subtitle="Your connected Gmail conversations." /><div className="mail-empty-state" role="alert"><Mail size={28} aria-hidden="true" /><h2>Mailbox accounts could not be loaded</h2><p>Check the workspace connection and try again.</p><button type="button" className="secondary-action" onClick={() => void accounts.refetch()}>Try again</button></div></div>;
  }

  // Honest empty state: no Google mailbox connected yet.
  if (!accounts.data || accounts.data.length === 0 || accountId === null || !account) {
    const configured = gmailStatus.data?.configured === true;
    return (
      <div className="workspace-page mail-workspace page-focused flex h-full flex-col">
        <PageHeader
          eyebrow="Outreach"
          title="Correspondence"
          subtitle="Your connected Gmail, inside LeadHunter Pro."
        />
        <div className="mt-6 ui-panel rounded-xl border border-white/5 bg-white/[0.02] p-6 text-[13px] text-slate-400">
          <Mail className="w-6 h-6 text-indigo-400 mb-3" />
          <p className="text-slate-300 font-medium mb-1">No Gmail connected yet.</p>
          <p className="mb-4">
            Connect your Gmail in Settings to browse, read, reply and export
            addresses from it right here.
          </p>
          {gmailStatus.isPending ? (
            <p role="status">Checking Gmail connection availability…</p>
          ) : gmailStatus.isError ? (
            <p role="alert">Gmail connection availability could not be checked. <button type="button" className="min-h-11 underline" onClick={() => void gmailStatus.refetch()}>Try again</button></p>
          ) : configured ? (
            <button
              onClick={() => {
                window.location.href = googleAuthorizeUrl();
              }}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-[13px] font-semibold text-white hover:bg-indigo-500"
            >
              + Connect Gmail
            </button>
          ) : (
            <p className="text-amber-300">
              Gmail connection is unavailable in this workspace. See Settings for connection details.
            </p>
          )}
        </div>
      </div>
    );
  }

  return (
    // Full-height auto-adjust layout: the shell's <main> is exactly the
    // viewport (App.tsx h-screen), so this screen fills it and the
    // list/reading panes split whatever space is LEFT after the header,
    // account bar, export panel and folder tabs — no fixed
    // calc(100vh-…) guesses that break when a panel opens.
    <div className="workspace-page inbox-page mail-workspace flex h-full flex-col">
      {/* Title + account controls share ONE row: the old separate account
          bar left the whole top-right of the screen empty while the panes
          below fought for height. */}
      <div className="outreach-page-header shrink-0">
        <PageHeader
          eyebrow="Outreach"
          title="Correspondence"
          subtitle="Read the conversation, keep the context and write the next reply."
        />
        <div className="flex flex-wrap items-center gap-3 pb-1">
          {accounts.data.length > 1 ? (
            <div className="relative">
              <select
                aria-label="Mailbox account"
                value={accountId}
                onChange={(e) => {
                  setAccountId(Number(e.target.value));
                  resetView();
                }}
                className="appearance-none bg-white/[0.04] border border-white/5 rounded-lg pl-3.5 pr-9 py-2 text-[13px] text-slate-300 outline-none focus:ring-2 focus:ring-indigo-500/40"
              >
                {accounts.data.map((a) => (
                  <option key={a.id} value={a.id} className="bg-[#0D1017]">
                    {a.email}
                  </option>
                ))}
              </select>
              <ChevronDown className="w-3.5 h-3.5 text-slate-500 absolute right-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            </div>
          ) : (
            <span className="text-[13px] text-slate-400 flex items-center gap-2">
              <Mail className="w-4 h-4 text-indigo-400" />
              {account!.email}
            </span>
          )}

          {inboxEnabled && (
            <button
              onClick={() => { send.reset(); setShowCc(false); setDraft(emptyDraft(accountId!, account.email)); }}
              disabled={!canSend || send.isPending}
              className="rounded-lg bg-indigo-600 px-3.5 py-2 text-[13px] font-semibold text-white hover:bg-indigo-500"
            >
              Compose
            </button>
          )}

          <button
            onClick={() => setExportOpen((v) => !v)}
            className="flex items-center gap-2 rounded-lg border border-white/10 bg-white/[0.03] px-3.5 py-2 text-[13px] text-slate-300 hover:bg-white/[0.06]"
          >
            <FileSpreadsheet className="w-4 h-4 text-emerald-400" />
            Export addresses
          </button>
        </div>
      </div>

      {!draft && <SendingPolicyNotice policy={sendingPolicy} />}

      {banner && (
        <div
          role={banner.ok ? "status" : "alert"}
          className={`mt-4 flex shrink-0 items-start justify-between gap-2.5 rounded-lg border px-4 py-3 text-[13px] ${
            banner.ok
              ? "border-emerald-500/25 bg-emerald-500/10 text-emerald-300"
              : "border-rose-500/25 bg-rose-500/10 text-rose-300"
          }`}
        >
          <span>{banner.text}</span>
          <button onClick={() => setBanner(null)} aria-label="Dismiss notice" className="text-current/70 hover:text-current">
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {needsReconnect && (
        <div className="mt-4 flex shrink-0 items-start gap-2.5 rounded-lg border border-amber-500/25 bg-amber-500/10 px-4 py-3 text-[13px] text-amber-300">
          <span>
            {account!.email} needs a reconnect —{" "}
            <a className="underline" href={googleAuthorizeUrl()}>connect it again</a>{" "}
            to refresh its access (and grant the newer star/trash permissions).
          </span>
        </div>
      )}

      {/* Connected before gmail.modify existed: reading/replying work, but
          the label actions (star, trash, archive, mark-unread) honestly
          can't — say so up front instead of a 409 on the first click. */}
      {account && account.status === "connected" &&
        !account.scopes.includes("gmail.modify") && (
        <div className="mt-3 flex shrink-0 flex-wrap items-center gap-x-1.5 rounded-lg border border-amber-500/25 bg-amber-500/10 px-4 py-2 text-[12.5px] text-amber-300">
          <span>
            Star, trash, archive and mark-unread are off for {account.email}
            (it was connected before those actions existed) —{" "}
            <a className="underline" href={googleAuthorizeUrl()}>reconnect it once</a>{" "}
            to enable them.
          </span>
        </div>
      )}

      {account.status === "connected" && (!canRead || !canSend) && <div role="status" className="mt-3 rounded-lg border border-amber-500/25 bg-amber-500/10 px-4 py-3 text-[13px] text-amber-300">{!canRead ? "Mailbox reading permission is missing. " : ""}{!canSend ? "Sending permission is missing. " : ""}<a className="underline" href={googleAuthorizeUrl()}>Reconnect Gmail</a> to grant access.</div>}

      {/* Export panel — the single-click XLSX of addresses */}
      {exportOpen && (
        <div className="mt-3 shrink-0 ui-panel rounded-xl border border-white/5 bg-white/[0.02] p-4">
          <div className="flex flex-wrap items-end gap-4">
            <label className="text-[12px] text-slate-400">
              <span className="block mb-1.5">Source</span>
              <select
                value={exportSource}
                onChange={(e) => setExportSource(e.target.value as "sent" | "received")}
                className="bg-white/[0.04] border border-white/5 rounded-lg px-3 py-2 text-[13px] text-slate-300 outline-none"
              >
                <option value="sent" className="bg-[#0D1017]">Sent — everyone I emailed</option>
                <option value="received" className="bg-[#0D1017]">Received — persons only (no services)</option>
              </select>
            </label>

            <label className="text-[12px] text-slate-400">
              <span className="block mb-1.5">Range</span>
              <select
                value={exportRange}
                onChange={(e) => setExportRange(e.target.value as "complete" | "year" | "custom")}
                className="bg-white/[0.04] border border-white/5 rounded-lg px-3 py-2 text-[13px] text-slate-300 outline-none"
              >
                <option value="complete" className="bg-[#0D1017]">Complete</option>
                <option value="year" className="bg-[#0D1017]">Year</option>
                <option value="custom" className="bg-[#0D1017]">Custom dates</option>
              </select>
            </label>

            {exportRange === "year" && (
              <label className="text-[12px] text-slate-400">
                <span className="block mb-1.5">Year</span>
                <select
                  value={exportYear}
                  onChange={(e) => setExportYear(Number(e.target.value))}
                  className="bg-white/[0.04] border border-white/5 rounded-lg px-3 py-2 text-[13px] text-slate-300 outline-none"
                >
                  {YEARS.map((y) => (
                    <option key={y} value={y} className="bg-[#0D1017]">{y}</option>
                  ))}
                </select>
              </label>
            )}

            {exportRange === "custom" && (
              <>
                <label className="text-[12px] text-slate-400">
                  <span className="block mb-1.5">From</span>
                  <input
                    type="date"
                    value={exportFrom}
                    onChange={(e) => setExportFrom(e.target.value)}
                    className="bg-white/[0.04] border border-white/5 rounded-lg px-3 py-2 text-[13px] text-slate-300 outline-none"
                  />
                </label>
                <label className="text-[12px] text-slate-400">
                  <span className="block mb-1.5">To</span>
                  <input
                    type="date"
                    value={exportTo}
                    onChange={(e) => setExportTo(e.target.value)}
                    className="bg-white/[0.04] border border-white/5 rounded-lg px-3 py-2 text-[13px] text-slate-300 outline-none"
                  />
                </label>
              </>
            )}

            <button
              disabled={
                exportXlsx.isPending ||
                !canRead ||
                (exportRange === "custom" && (!exportFrom || !exportTo || exportFrom > exportTo))
              }
              onClick={() => exportXlsx.mutate()}
              className="flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-[13px] font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              <Download className="w-4 h-4" />
              {exportXlsx.isPending ? "Exporting…" : "Download XLSX"}
            </button>
          </div>
          {exportXlsx.isPending && (
            <p className="mt-3 text-[12px] text-slate-500">
              Scanning the mailbox — a large inbox can take a minute or two.
            </p>
          )}
          {exportSource === "received" && !exportXlsx.isPending && (
            <p className="mt-3 text-[12px] text-slate-500">
              Received export keeps only senders that look like real persons —
              services like Facebook/Instagram notifications and role addresses
              (info@, noreply@…) are filtered out.
            </p>
          )}
        </div>
      )}

      {mode.isPending && <p role="status" className="mt-3 text-[13px] text-slate-400">Checking mailbox availability…</p>}
      {mode.isError && <div role="alert" className="mt-3 shrink-0 rounded-xl border border-rose-400/20 bg-rose-500/10 p-4 text-[13px] text-rose-300">Mailbox availability could not be checked. <button type="button" className="min-h-11 underline" onClick={() => void mode.refetch()}>Try again</button></div>}
      {mode.data?.inbox_enabled === false && !mode.isError && (
        <div className="mt-3 shrink-0 ui-panel rounded-xl border border-white/5 bg-white/[0.02] p-6 text-[13px] text-slate-400">
          The Gmail inbox interface is currently disabled by the administrator.
          The address export above still works — use it to download your
          email addresses.
        </div>
      )}

      {inboxEnabled && (
        <>
      {/* Folder tabs + search */}
      <div className="mail-folder-toolbar mt-5 flex shrink-0 flex-wrap items-center gap-2">
        {FOLDERS.map(({ key, label, icon: Icon }) => (
          <button
            key={key}
            aria-pressed={folder === key}
            onClick={() => {
              setFolder(key);
              resetView();
            }}
            className={`flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-[13px] transition-colors ${
              folder === key
                ? "bg-indigo-500/15 text-white"
                : "text-slate-400 hover:bg-white/[0.04] hover:text-slate-200"
            }`}
          >
            <Icon className="w-3.5 h-3.5" strokeWidth={1.75} />
            {label}
          </button>
        ))}

        <form
          className="ml-auto w-full sm:w-auto"
          onSubmit={(e) => {
            e.preventDefault();
            setSearchQ(searchInput.trim());
            resetView();
          }}
        >
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              aria-label="Search this mailbox"
              placeholder="Search mailbox…"
              className="w-full bg-white/[0.04] border border-white/5 rounded-lg pl-9 pr-3 py-2 text-[13px] text-slate-300 placeholder:text-slate-500 outline-none focus:ring-2 focus:ring-indigo-500/40 sm:w-80"
            />
          </div>
        </form>
      </div>

      {/* List + reading pane — flex-1 min-h-0: the panes auto-adjust to
          whatever viewport height is left, and each scrolls on its own.
          Below lg (or whenever a message is open on a narrow screen) the
          two panes swap: list, or the open message with a Back button. */}
      <div className="mail-split-view mt-4 grid min-h-0 flex-1 grid-cols-1 gap-4 lg:grid-cols-[minmax(300px,360px)_1fr]">
        <div
          className={`mail-message-list min-h-0 overflow-hidden ui-panel rounded-xl border border-white/5 bg-white/[0.02] ${
            openId ? "hidden lg:flex" : "flex"
          } flex-col`}
        >
          <div className="mail-list-heading"><span>{FOLDERS.find((item) => item.key === folder)?.label}</span><small>{page.data ? `About ${page.data.total_estimate.toLocaleString()} messages` : "Your conversations"}</small></div>
          <div ref={listRef} className="min-h-0 flex-1 divide-y divide-white/5 overflow-y-auto">
            {page.isLoading && (
              <p className="p-4 text-[13px] text-slate-500">Loading messages…</p>
            )}
            {page.isError && (
              <p role="alert" className="p-4 text-[13px] text-rose-300">
                {page.error instanceof ApiError ? page.error.message : "Gmail could not be reached."}
                <button type="button" onClick={() => void page.refetch()} className="ml-2 underline">Try again</button>
              </p>
            )}
            {page.data && page.data.messages.length === 0 && (
              <div className="mail-list-empty" role="status">
                <strong>{searchQ ? "No matching messages" : "This folder is empty"}</strong>
                <p>{searchQ ? `Try a different search for “${searchQ}”, or return to this folder's messages.` : "Choose another folder to continue your conversations."}</p>
                {searchQ && <button type="button" onClick={() => { setSearchInput(""); setSearchQ(""); resetView(); }}>Clear search</button>}
              </div>
            )}
            {page.data?.messages.map((m) => (
              <div key={m.id} className={`mail-message-row ${openId === m.id ? "is-selected" : ""} ${m.unread ? "is-unread" : ""}`}>
                <button type="button" className="mail-star-button"
                  aria-label={m.starred ? `Remove star from ${m.subject || "message"}` : `Star ${m.subject || "message"}`}
                  aria-pressed={m.starred} disabled={modify.isPending || !canModify}
                  onClick={() => modify.mutate({ message_id: m.id,
                    add: m.starred ? [] : ["STARRED"], remove: m.starred ? ["STARRED"] : [] })}>
                  <Star size={16} className={m.starred ? "text-amber-500 fill-amber-500" : "text-slate-400"} aria-hidden="true" />
                </button>
                <button type="button" className="mail-message-select" onClick={() => setOpenId(m.id)} aria-pressed={openId === m.id}>
                  <div className="mail-message-meta">
                    <span className="mail-message-sender">{folder === "sent" ? `To: ${displayAddress(m.to)}` : displayAddress(m.from)}</span>
                    <time className="mail-message-date">{fmtDate(m.date)}</time>
                  </div>
                  <div className="mail-message-subject">{m.unread && <><span className="mail-unread-dot" aria-hidden="true" /><span className="sr-only">Unread: </span></>}<span className="mail-message-subject-text">{m.subject || "(no subject)"}</span></div>
                  <p className="mail-message-snippet">{m.snippet}</p>
                </button>
              </div>
            ))}
          </div>

          {/* Token pagination */}
          <div className="flex shrink-0 items-center justify-between border-t border-white/5 px-4 py-2 text-[12px] text-slate-500">
            <button
              onClick={goNewer}
              disabled={tokens.length <= 1}
              className="flex items-center gap-1 rounded px-2 py-1 hover:bg-white/[0.05] disabled:opacity-30"
            >
              <ChevronLeft className="w-3.5 h-3.5" /> Newer
            </button>
            {page.data ? `${page.data.total_estimate} messages` : ""}
            <button
              onClick={goOlder}
              disabled={!page.data?.next_page_token}
              className="flex items-center gap-1 rounded px-2 py-1 hover:bg-white/[0.05] disabled:opacity-30"
            >
              Older <ChevronRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        {/* Reading pane — hidden until a message is open below lg; beside
            the list from lg up. Its inner area scrolls; the pane itself
            fills the remaining column height. */}
        <div
          className={`mail-reading-pane min-h-0 flex-col overflow-hidden ui-panel rounded-xl border border-white/5 bg-white/[0.02] ${
            openId ? "flex" : "hidden lg:flex"
          }`}
        >
          <div className="min-h-0 flex-1 overflow-y-auto">
            {openId && (
              <div className="px-5 pt-4">
                <button
                  onClick={() => setOpenId(null)}
                  className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-1.5 text-[12.5px] text-slate-300 hover:bg-white/[0.06]"
                >
                  <ChevronLeft className="w-3.5 h-3.5" /> Back to list
                </button>
              </div>
            )}
            {!openId && (
              <div className="mail-reading-empty h-full flex flex-col items-center justify-center text-slate-500 p-8">
                <MailOpen className="w-8 h-8 mb-3 opacity-50" />
                <h2>A conversation belongs here.</h2><p>Choose a message to read the details, reply or plan your next step.</p>
              </div>
            )}
            {openId && message.isLoading && (
              <p className="p-4 text-[13px] text-slate-500">Loading message…</p>
            )}
            {openId && message.isError && (
              <p role="alert" className="p-4 text-[13px] text-rose-300">
                {message.error instanceof ApiError ? message.error.message : "The message could not be read."}
                <button type="button" onClick={() => void message.refetch()} className="ml-2 underline">Try again</button>
              </p>
            )}
            {message.data && (
              <div className="p-5">
              {/* Header block */}
              <div className="flex items-start gap-3">
                <div className="min-w-0 flex-1">
                  <h2 className="mail-reading-subject text-[15px] font-semibold text-white break-words">
                    {message.data.headers.subject || "(no subject)"}
                  </h2>
                  <p className="mt-1 text-[12.5px] text-slate-400">
                    <span className="text-slate-500">From </span>
                    {message.data.headers.from || "(unknown)"}
                    <CopyButton
                      value={bareAddresses(message.data.headers.from)}
                      label="sender address"
                    />
                  </p>
                  <p className="text-[12.5px] text-slate-400">
                    <span className="text-slate-500">To </span>
                    {message.data.headers.to || "(unknown)"}
                    {message.data.headers.cc && (
                      <><span className="text-slate-500"> · Cc </span>{message.data.headers.cc}</>
                    )}
                    <CopyButton
                      value={bareAddresses(
                        [message.data.headers.to, message.data.headers.cc]
                          .filter(Boolean)
                          .join(", "),
                      )}
                      label="recipient addresses"
                    />
                  </p>
                  <p className="mt-0.5 text-[11.5px] text-slate-500">
                    {fmtDate(message.data.headers.date)}
                  </p>
                </div>
              </div>

              {/* Actions */}
              <div className="mail-reading-actions mt-3 flex flex-wrap gap-2">
                <button
                  disabled={!canSend || send.isPending}
                  onClick={() => { send.reset(); startReply(message.data!); }}
                  className="flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-[12.5px] font-semibold text-white hover:bg-indigo-500"
                >
                  <Reply className="w-3.5 h-3.5" /> Reply
                </button>
                <button
                  disabled={!canSend || send.isPending}
                  onClick={() => { send.reset(); startForward(message.data!); }}
                  className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-1.5 text-[12.5px] text-slate-300 hover:bg-white/[0.06]"
                >
                  <Forward className="w-3.5 h-3.5" /> Forward
                </button>
                <button
                  disabled={!canModify || modify.isPending}
                  onClick={() =>
                    modify.mutate({
                      message_id: message.data!.id,
                      add: message.data!.starred ? [] : ["STARRED"],
                      remove: message.data!.starred ? ["STARRED"] : [],
                    })
                  }
                  className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-1.5 text-[12.5px] text-slate-300 hover:bg-white/[0.06]"
                >
                  <Star
                    className={`w-3.5 h-3.5 ${message.data.starred ? "text-amber-400 fill-amber-400" : ""}`}
                  />
                  {message.data.starred ? "Unstar" : "Star"}
                </button>
                <button
                  disabled={!canModify || modify.isPending}
                  onClick={() =>
                    modify.mutate({
                      message_id: message.data!.id,
                      add: ["UNREAD"],
                      remove: [],
                    })
                  }
                  className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-1.5 text-[12.5px] text-slate-300 hover:bg-white/[0.06]"
                >
                  <MailOpen className="w-3.5 h-3.5" /> Mark unread
                </button>
                <button
                  disabled={!canModify || modify.isPending}
                  onClick={() =>
                    modify.mutate({
                      message_id: message.data!.id,
                      add: [],
                      remove: ["INBOX"],
                    })
                  }
                  className="flex items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-1.5 text-[12.5px] text-slate-300 hover:bg-white/[0.06]"
                >
                  <Archive className="w-3.5 h-3.5" /> Archive
                </button>
                <button
                  disabled={!canModify || modify.isPending}
                  onClick={() =>
                    modify.mutate({
                      message_id: message.data!.id,
                      add: ["TRASH"],
                      remove: ["INBOX"],
                    })
                  }
                  className="flex items-center gap-1.5 rounded-lg border border-rose-500/25 bg-rose-500/10 px-3 py-1.5 text-[12.5px] text-rose-300 hover:bg-rose-500/20"
                >
                  <Trash2 className="w-3.5 h-3.5" /> Trash
                </button>
              </div>

              {/* Body — the HTML part in a sandboxed iframe (scripts can never
                  run: sandbox with no allow-* permissions), else plain text.
                  The iframe can't auto-size (sandbox blocks reading its
                  content), so it takes a share of the viewport and the pane
                  scrolls around it. */}
              <div className="mt-4">
                {message.data.html ? (
                  <iframe
                    title="Message body"
                    sandbox=""
                    srcDoc={`<!doctype html><meta charset="utf-8"><style>body{font:15px/1.75 system-ui,sans-serif;color:#222;margin:0;padding:2px;word-wrap:break-word}img{max-width:100%}a{color:#4f46e5}</style>${message.data.html}`}
                    className="h-[60vh] min-h-[280px] w-full rounded-lg border border-white/5 bg-white"
                  />
                ) : (
                  <pre className="whitespace-pre-wrap text-[13px] text-slate-300 font-sans">
                    {message.data.text || "(empty message)"}
                  </pre>
                )}
              </div>

              {/* Attachments */}
              {message.data.attachments.length > 0 && (
                <div className="mt-4 border-t border-white/5 pt-3">
                  <p className="mb-2 text-[12px] text-slate-500">
                    {message.data.attachments.length} attachment{message.data.attachments.length > 1 ? "s" : ""}
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {message.data.attachments.map((a) => (
                      <button
                        key={a.attachment_id}
                        onClick={() =>
                          api
                            .gmailAttachment(accountId!, message.data!.id, a.attachment_id, a.filename)
                            .catch((e) =>
                              setBanner({
                                ok: false,
                                text: e instanceof ApiError ? e.message : "Attachment download failed.",
                              }),
                            )
                        }
                        className="flex items-center gap-2 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-2 text-[12.5px] text-slate-300 hover:bg-white/[0.06]"
                        title={`Download ${a.filename} (${fmtSize(a.size)})`}
                      >
                        <Paperclip className="w-3.5 h-3.5 text-indigo-400" />
                        <span className="max-w-[220px] truncate">{a.filename}</span>
                        <span className="text-slate-500">{fmtSize(a.size)}</span>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
          </div>
        </div>
      </div>

      {/* Compose / reply / forward modal — fits (and scrolls inside) any
          window height, wide or short. */}
      {draft && (
        <DialogSurface onClose={() => setDraft(null)} labelledBy="mail-compose-heading" className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
          <div className="mail-composer max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-xl border border-white/10 bg-[#0D1017] p-5">
            <div className="flex items-center justify-between mb-4">
              <h3 id="mail-compose-heading" className="text-[18px] font-semibold text-white">
                {draft.mode === "reply" ? "Reply" : draft.mode === "forward" ? "Forward" : "New email"}
              </h3>
              <button type="button" aria-label="Close email composer" onClick={() => setDraft(null)} className="topbar-icon">
                <X className="w-4 h-4" />
              </button>
            </div>

            <p className="mail-compose-account"><Mail size={16} aria-hidden="true" /><span>From {draft.account_email}</span></p>
            <div className="space-y-2.5">
              <label htmlFor="compose-to" className="block text-xs text-muted">To</label><input
                id="compose-to" name="to" type="text" inputMode="email" autoComplete="off" spellCheck={false}
                value={draft.to}
                onChange={(e) => setDraft({ ...draft, to: e.target.value })}
                placeholder="name@company.com…"
                className={INPUT}
              />
              {showCc && (
                <>
                  <label htmlFor="compose-cc" className="block text-xs text-muted">Cc</label><input
                    id="compose-cc" name="cc" type="text" inputMode="email" autoComplete="off" spellCheck={false}
                    value={draft.cc}
                    onChange={(e) => setDraft({ ...draft, cc: e.target.value })}
                    placeholder="Cc"
                    className={INPUT}
                  />
                  <label htmlFor="compose-bcc" className="block text-xs text-muted">Bcc</label><input
                    id="compose-bcc" name="bcc" type="text" inputMode="email" autoComplete="off" spellCheck={false}
                    value={draft.bcc}
                    onChange={(e) => setDraft({ ...draft, bcc: e.target.value })}
                    placeholder="Bcc"
                    className={INPUT}
                  />
                </>
              )}
              {!showCc && (
                <button
                  onClick={() => setShowCc(true)}
                  className="text-[12px] text-indigo-400 hover:text-indigo-300"
                >
                  + Cc / Bcc
                </button>
              )}
              <label htmlFor="compose-subject" className="block text-xs text-muted">Subject</label><input
                id="compose-subject" name="subject" autoComplete="off"
                value={draft.subject}
                onChange={(e) => setDraft({ ...draft, subject: e.target.value })}
                placeholder="Subject"
                className={INPUT}
              />
              <label htmlFor="compose-message" className="block text-xs text-muted">Message</label><textarea
                id="compose-message" name="message"
                value={draft.body}
                onChange={(e) => setDraft({ ...draft, body: e.target.value })}
                placeholder="Write your message…"
                rows={10}
                className={`${INPUT} resize-y`}
              />
            </div>

            {send.isError && (
              <p role="alert" className="mt-3 text-[12.5px] text-rose-300">
                {send.error instanceof ApiError ? send.error.message : "The send failed."}
              </p>
            )}

            <SendingPolicyNotice policy={sendingPolicy} />
            {(!inboxEnabled || draftAccount?.status !== "connected" || !draftAccount.scopes.includes("gmail.send")) && <p role="alert" className="mt-3 text-[12.5px] text-amber-300">{!inboxEnabled ? "Sending is unavailable while mailbox access is disabled or its availability cannot be confirmed. Your draft is preserved." : "This draft's sending account is unavailable or missing sending permission. Reconnect that mailbox before sending."}</p>}

            <div className="mt-4 flex justify-end gap-2">
              <button
                onClick={() => setDraft(null)}
                className="rounded-lg border border-white/10 px-4 py-2 text-[13px] text-slate-300 hover:bg-white/[0.05]"
              >
                Discard
              </button>
              <button
                onClick={() => send.mutate(draft)}
                disabled={!draftCanSend || send.isPending || draft.to.trim().length < 3 || !draft.subject.trim() || !draft.body.trim()}
                className="flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-[13px] font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                <Send className="w-4 h-4" />
                {send.isPending ? "Sending…" : "Send"}
              </button>
            </div>
          </div>
        </DialogSurface>
      )}
        </>
      )}
    </div>
  );
}
