import { useCallback, useMemo, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { AuthContext, type AuthState, type AuthUser } from "../contexts/AuthContext";
import type { Campaign, CampaignCreateInput, CampaignFollowup, CampaignSend, CrmState, EmailAccount, GmailMessage, GmailMessageRow, Job, LeadDetail, LeadSummary, PhoneCallAction, PhoneCallEvent, PhoneLead, PhoneSaved } from "../types";

/** Imported only by the DEV/local-host branch in main.tsx. Every record is fictional. */
const DEMO_USER: AuthUser = { id: "preview-admin", username: "admin4269", name: "Alex Morgan", is_admin: true, admin_permissions: ["overview", "users", "data", "lanes", "keys", "caches", "audit"], is_platform_admin: true, category: "both" };
const now = () => new Date().toISOString();
const day = (offset = 0) => new Date(Date.now() - offset * 86_400_000).toISOString().slice(0, 10);
const timestamp = (offset = 0, hour = 10) => `${day(offset)}T${String(hour).padStart(2, "0")}:00:00Z`;
const locations = [
  { city: "Austin", state: "TX", name: "Texas" }, { city: "San Diego", state: "CA", name: "California" },
  { city: "Portland", state: "OR", name: "Oregon" }, { city: "Orlando", state: "FL", name: "Florida" },
  { city: "Seattle", state: "WA", name: "Washington" }, { city: "Brooklyn", state: "NY", name: "New York" },
  { city: "Baltimore", state: "MD", name: "Maryland" }, { city: "Minneapolis", state: "MN", name: "Minnesota" },
];
const names = ["Ridgepoint Construction", "Summit Commercial Builders", "Northline Electric", "Harbor Mechanical", "Westbrook General Contractors", "Cedarcrest Construction", "Atlas Siteworks", "Oak & Stone Builders", "Meridian Contracting", "Parkside Electrical", "Clearwater Mechanical", "Pioneer Construction", "Urbanline Builders", "Highland Concrete", "Bridgeway Contractors", "Bluefield Construction", "Foundry Commercial", "Sierra Building Group", "Evergreen Contracting", "Coastal Build Partners", "Prairie Construction", "Cornerstone Electric", "Redwood Builders", "Compass Contractors", "Sterling Mechanical", "Lakefront Construction", "Union Siteworks", "Beacon Commercial", "Silverline Builders", "Fieldstone Contracting", "Canyon General Contractors", "Eastgate Construction", "Granite Building Group", "Maplewood Builders", "Stonebridge Electric", "Crosswind Construction", "Brookfield Commercial", "Timberline Contractors", "Valley Mechanical", "Landmark Builders"];
const people = ["Maria Chen", "James Wilson", "Daniel Brooks", "Olivia Parker", "Michael Reed", "Sarah Mitchell", "David Kim", "Emma Hughes"];
const trades = ["General Contractors", "General Contractors", "Electrical", "HVAC", "General Contractors", "General Contractors", "Concrete", "General Contractors"];
let leads: LeadSummary[] = names.map((company, index) => {
  const location = locations[index % locations.length];
  const domain = `${company.toLowerCase().replace(/[^a-z]+/g, "-").replace(/-$/, "")}.test`;
  return { email: `hello@${domain}`, domain, company, person: index % 6 === 4 ? "" : people[index % people.length], role: index % 6 === 4 ? "" : ["Owner", "Preconstruction Manager", "President", "Operations Director"][index % 4], bound: index % 6 !== 4, linkedin: index % 6 === 4 ? "" : `https://network.test/profile/${index + 1}`, phone: `+120255501${String(index).padStart(2, "0")}`, score: Number((5.8 + (index % 9) * .45).toFixed(1)), recommendation: index % 5 === 3 ? "nurture" : index % 9 === 7 ? "skip" : "contact_now", intent: "Commercial construction and estimating support", reason: "Sample research indicates commercial project activity; review the evidence before outreach.", timing: index % 3 === 0 ? "now" : "within_30_days", source: `${trades[index % trades.length]} · ${location.city} ${location.state}`, created_at: day(index % 20), folder: index < 12 ? "" : index % 3 === 0 ? "Priority contractors" : "Texas outreach", tags: index % 2 === 0 ? ["Commercial"] : ["Local contractors"], crm_status: ["researched", "qualified", "contacted", "interested"][index % 4], next_action: index % 4 === 3 ? "Review project requirements" : "" };
});
const folderCatalog = new Set(["Priority contractors", "Texas outreach", "Follow up"]);
const crm = new Map<string, CrmState>();

function detailFor(lead: LeadSummary): LeadDetail {
  const index = names.indexOf(lead.company);
  const location = locations[Math.max(0, index) % locations.length];
  const fact = (claim: string) => ({ claim, source_url: `https://${lead.domain}/about`, source_type: "company_website", confidence: "high", source_note: "Fictional local preview evidence" });
  return { email: lead.email, domain: lead.domain, refined_domain: lead.domain, refined_company: lead.company,
    company: { name: lead.company, industry: trades[Math.max(0, index) % trades.length], location: `${location.city}, ${location.name}`, website: `https://${lead.domain}`, facts: [fact("Commercial construction and renovation projects"), fact(`Based in ${location.city}, ${location.name}`), fact("Preconstruction, project management and field coordination")] },
    person: { name: lead.person, role: lead.role, role_relevance: lead.bound, bound: lead.bound, linkedin: lead.linkedin, evidence: lead.bound ? [fact(`${lead.person} is listed as ${lead.role} in this sample company profile`)] : [] },
    intent: { needs_estimation: "potential", signal: "Commercial project pipeline", reason: lead.reason, evidence: [fact("Sample portfolio includes commercial tenant improvement projects")] },
    timing: { window: lead.timing, reason: "A sample project notice provides a reason to review current requirements.", events: [fact("Sample commercial project planning update")] }, fit: "Construction estimating support", potential_score: lead.score, recommendation: lead.recommendation,
    sources_checked: [`https://${lead.domain}`, `https://${lead.domain}/projects`, `https://${lead.domain}/team`], source_errors: {}, created_at: lead.created_at, folder: lead.folder, tags: lead.tags, crm_status: lead.crm_status, next_action: lead.next_action,
    signal_intelligence: { company_id: lead.domain, company_name: lead.company, recent_activity: [{ event_id: "preview-project", event_type: "project_planning", occurred_at: day(2), confidence: .85, recency: "recent", evidence_ids: ["preview-source"] }], signals: [{ signal_id: "preview-signal", signal_type: "Commercial project activity", strength: "moderate", score: 7, recency: "recent", contradiction: [], event_count: 1, independent_source_count: 1 }], pain_hypotheses: [], recommended_angle: "Commercial estimating support", outreach_trigger: { strength: "moderate", wording: "Ask whether their upcoming project needs estimating support.", evidence_ids: ["preview-source"] }, coverage: { company: true, project: true } } };
}

let jobs: Job[] = [0, 1, 2].map((index) => ({ id: `preview-run-${index + 1}`, query: { trade: trades[index], location: `${locations[index].city}, ${locations[index].name}`, target_emails: 10, search_name: ["Austin commercial", "California contractors", "Oregon electrical"][index], folder: "Priority contractors" }, state: "completed", events: [{ phase: "research", step: 10, total: 10, message: "Sample company research complete", email: "", data: null, ts: timestamp(index) }], results: leads.slice(index * 10, index * 10 + 10).map((lead) => ({ email: lead.email, domain: lead.domain, company: lead.company, person: lead.person, bound: lead.bound, score: lead.score, recommendation: lead.recommendation, intent: lead.intent, timing: lead.timing })), pass_log: [], error: null, created_at: timestamp(index), updated_at: timestamp(index, 11), elapsed_s: [132, 186, 154][index], working_leads: 10, leads_found: 10, shortfall: 0, shortfall_reason: "" }));

const allPhones: PhoneLead[] = leads.slice(0, 24).map((lead, index) => ({ id: index + 1, phone: lead.phone, person_name: lead.person, business_name: lead.company, trade: trades[index % trades.length], city: locations[index % locations.length].city, state: locations[index % locations.length].state, source: "Sample state contractor license board", license_status: "Active", source_url: `https://licenses.test/contractors/${index + 1}`, email: index % 4 === 0 ? "" : lead.email, email_source: index % 4 === 0 ? "" : `https://${lead.domain}/contact`, website: `https://${lead.domain}`, email_status: index % 4 === 0 ? "pending" : "found", voicemail_count: index % 5 === 0 ? 1 : 0 }));
let phoneSheet = allPhones.slice(0, 10);
let availablePhones = allPhones.slice(12);
let savedPhones: PhoneSaved[] = allPhones.slice(10, 12).map((phone, index) => ({ ...phone, id: 101 + index, kind: index ? "contact" : "lead", note: index ? "Send company introduction after the next call." : "Interested in commercial estimating. Follow up Thursday.", created_at: timestamp(1), updated_at: timestamp(0) }));
let phoneEvents: PhoneCallEvent[] = phoneSheet.slice(0, 5).map((phone, index) => ({ id: index + 1, lead_id: phone.id, phone: phone.phone, person_name: phone.person_name, business_name: phone.business_name, trade: phone.trade, state: phone.state, action: (["dialed", "no_answer", "follow_up", "dialed", "voicemail"] as PhoneCallAction[])[index], created_at: timestamp(0, 9 + index) }));
let accounts: EmailAccount[] = [{ id: 1, provider: "google", email: "alex@estimating-team.test", display_name: "Alex Morgan", status: "connected", scopes: "gmail.send gmail.readonly gmail.modify", created_at: timestamp(15) }, { id: 2, provider: "smtp", email: "projects@estimating-team.test", display_name: "Projects team", status: "connected", scopes: "", created_at: timestamp(8) }];
type PreviewCampaign = Campaign & { sends: CampaignSend[]; followups: CampaignFollowup[] };
let campaignList: PreviewCampaign[] = [0, 1, 2].map((index) => {
  const sends: CampaignSend[] = leads.slice(index * 8, index * 8 + 8).map((lead, row) => ({ id: index * 100 + row + 1, email: lead.email, step: 0, state: index === 2 ? "sent" : row < 4 ? "sent" : "pending", subject: "A quick introduction from our estimating team", sent_at: row < 4 || index === 2 ? timestamp(index, 9 + row) : "", not_before: timestamp(0, 16), attempts: row < 4 || index === 2 ? 1 : 0, error: "", account_id: 1, sender_email: accounts[0].email, opened_at: row < 2 ? timestamp(index, 14) : "", opened_count: row < 2 ? 1 : 0, replied_at: row === 0 ? timestamp(index, 15) : "" }));
  const sent = sends.filter((send) => send.state === "sent").length;
  return { id: index + 1, account_id: 1, account_ids: [1], name: ["Texas commercial introduction", "California contractor follow-up", "Oregon estimating outreach"][index], subject: "A quick introduction from our estimating team", body: "Hi {{first_name}},\n\nI wanted to introduce our construction estimating team. If you have a project where an extra set of estimating hands would help, I’d be glad to learn more.\n\nBest regards,\nAlex", status: ["running", "paused", "completed"][index], paused_reason: index === 1 ? "user" : "", resume_at: "", start_at: timestamp(2 + index), daily_limit: 30, delay_min_s: 180, delay_max_s: 300, ai_personalize: true, ai_compose: true, ai_signature: "Alex Morgan\nEstimating team", audience_source: "leads", sender_profile: "Construction estimating support for commercial contractors", created_at: timestamp(3 + index), updated_at: timestamp(0), pending: sends.length - sent, sent, failed: 0, skipped: 0, replied: 1, bounced: 0, account_email: accounts[0].email, account_emails: [accounts[0].email], step0_sent: sent, step0_pending: sends.length - sent, step0_failed: 0, step0_skipped: 0, step0_total: sends.length, followup_count: 2, followup_sent: 0, followup_pending: 2, followup_failed: 0, followup_skipped: 0, next_followup_at: timestamp(-2), sends, followups: [{ step: 1, after_days: 3, subject: "Following up on my introduction", body: "Hi {{first_name}},\nJust checking whether estimating support is useful for any upcoming work.\nBest regards,\nAlex" }, { step: 2, after_days: 7, subject: "Happy to help with future estimates", body: "Hi {{first_name}},\nFeel free to keep our team in mind for your next estimate.\nBest regards,\nAlex" }] };
});
let sendingPaused = false;
campaignList.forEach((campaign, index) => {
  const followups: CampaignSend[] = campaign.sends.slice(1, 3).map((send, position) => ({ ...send, id: campaign.id * 1000 + position, step: position + 1, subject: campaign.followups[position].subject, state: index === 2 ? "sent" : "pending", sent_at: index === 2 ? timestamp(0, 11 + position) : "", not_before: timestamp(index === 2 ? 0 : -3 - position), opened_at: "", opened_count: 0, replied_at: "" }));
  campaign.sends.push(...followups);
  campaign.sent = campaign.sends.filter((send) => send.state === "sent").length;
  campaign.pending = campaign.sends.filter((send) => send.state === "pending").length;
  campaign.followup_sent = followups.filter((send) => send.state === "sent").length;
  campaign.followup_pending = followups.filter((send) => send.state === "pending").length;
  campaign.next_followup_at = index === 2 ? "" : followups[0].not_before;
});
let aiEnabled = true;
const users = [{ id: "preview-admin", username: "admin4269", name: "Alex Morgan", email: "alex@estimating-team.test", is_admin: true, admin_permissions: DEMO_USER.admin_permissions, created_at: timestamp(25), phone_daily_limit: 250, phone_daily_used: 10, import_daily_limit: 100, import_daily_used: 0 }, { id: "preview-caller", username: "jordan", name: "Jordan Lee", email: "jordan@estimating-team.test", is_admin: false, admin_permissions: [], created_at: timestamp(12), phone_daily_limit: 100, phone_daily_used: 12, import_daily_limit: 50, import_daily_used: 0 }, { id: "preview-researcher", username: "sam", name: "Sam Rivera", email: "sam@estimating-team.test", is_admin: false, admin_permissions: [], created_at: timestamp(8), phone_daily_limit: 100, phone_daily_used: 8, import_daily_limit: 50, import_daily_used: 0 }];
const tenants = [{ id: "preview-team", name: "Estimating team", member_count: users.length }];
const messageSubjects = ["Re: Estimating support for our upcoming project", "Project details for the office renovation", "Thanks for getting in touch", "Commercial build schedule", "A quick introduction from our estimating team"];
let messages: GmailMessageRow[] = messageSubjects.map((subject, index) => ({ id: `preview-message-${index + 1}`, thread_id: `preview-thread-${index + 1}`, from: `${people[index]} <${leads[index].email}>`, to: accounts[0].email, subject, date: timestamp(index < 3 ? 0 : 1, 9 + index), snippet: ["Hi Alex, thanks for reaching out. We have a commercial renovation coming up and would like to discuss estimating support.", "Here is the scope for the office renovation. Can we set up a quick call to review the plans?", "Thanks for the introduction. I’ll keep your team in mind for our next project.", "Our preconstruction team is reviewing the schedule for the next commercial build.", "I wanted to introduce our construction estimating team."][index], unread: index < 2, starred: index === 0 }));
let messageBodies = new Map<string, GmailMessage>(messages.map((message) => [message.id, { id: message.id, thread_id: message.thread_id, snippet: message.snippet, headers: { from: message.from, to: message.to, cc: "", subject: message.subject, date: message.date, "message-id": `<${message.id}@mail.test>`, "in-reply-to": "", references: "" }, labels: ["INBOX", ...(message.unread ? ["UNREAD"] : []), ...(message.starred ? ["STARRED"] : [])], text: `${message.snippet}\n\nBest regards,\n${people[messages.indexOf(message)]}`, html: "", attachments: [], unread: message.unread, starred: message.starred }]));

function json(value: unknown, status = 200, headers: Record<string, string> = {}) { return new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json", "X-Local-Preview": "design", ...headers } }); }
function error(message: string, status = 404) { return json({ detail: `Local preview: ${message}` }, status); }
function page<T>(rows: T[], params: URLSearchParams) { const offset = Number(params.get("offset") || 0); const limit = Number(params.get("limit") || 1000); return rows.slice(offset, offset + limit); }
function filterLeads(params: URLSearchParams) {
  const q = (params.get("q") || "").toLowerCase();
  return leads.filter((lead) => {
    const folder = params.get("folder");
    if (folder !== "*" && (folder || "") !== lead.folder) return false;
    if (q && ![lead.company, lead.person, lead.email, lead.role].join(" ").toLowerCase().includes(q)) return false;
    if (params.has("recommendation") && params.get("recommendation") && params.get("recommendation") !== lead.recommendation) return false;
    if (params.has("bound") && String(lead.bound) !== params.get("bound")) return false;
    if (params.get("min_score") && lead.score < Number(params.get("min_score"))) return false;
    if (params.get("source") && params.get("source") !== lead.source) return false;
    if (params.get("tag") && !lead.tags.includes(params.get("tag")!)) return false;
    if (params.get("date") && params.get("date") !== lead.created_at) return false;
    if (params.get("crm_status") && params.get("crm_status") !== lead.crm_status) return false;
    return true;
  });
}
function folderCounts() { return { folders: [...folderCatalog].map((name) => ({ name, count: leads.filter((lead) => lead.folder === name).length, created_at: timestamp(20) })), unfiled: leads.filter((lead) => !lead.folder).length, total: leads.length }; }
function phoneActivity(date: string) { const events = phoneEvents.filter((event) => event.created_at.startsWith(date)); const outcomes: Record<string, number> = {}; events.forEach((event) => { if (!["dialed", "copied"].includes(event.action)) outcomes[event.action] = (outcomes[event.action] || 0) + 1; }); return { date, dialed: events.filter((event) => event.action === "dialed").length, attempts: events.filter((event) => event.action === "dialed").length, unique_attempted: new Set(events.filter((event) => event.action === "dialed").map((event) => event.phone)).size, copied: events.filter((event) => event.action === "copied").length, zoom_clicks: events.filter((event) => event.action === "dialed").length, outcomes, events }; }
function recordPhone(phone: PhoneLead | PhoneSaved, action: PhoneCallAction) { const event: PhoneCallEvent = { id: phoneEvents.length + 1, lead_id: phone.id, phone: phone.phone, person_name: phone.person_name, business_name: phone.business_name, trade: phone.trade, state: phone.state, action, created_at: now() }; phoneEvents.unshift(event); return event; }
function activityRows() { return campaignList.flatMap((campaign) => campaign.sends.filter((send) => send.state === "sent").map((send) => ({ send_id: send.id, campaign_id: campaign.id, campaign_name: campaign.name, email: send.email, step: send.step, sent_at: send.sent_at, subject: send.subject, account_id: send.account_id, account_email: campaign.account_email, replied_at: send.replied_at, reply_subject: send.replied_at ? "Re: Estimating support for our upcoming project" : "", event_at: send.sent_at, reason: "" }))).sort((a, b) => b.sent_at.localeCompare(a.sent_at)); }
function sampleCampaign(input: CampaignCreateInput): PreviewCampaign { const id = Math.max(0, ...campaignList.map((campaign) => campaign.id)) + 1; const account = accounts.find((item) => item.id === input.account_id) || accounts[0]; const recipients = input.emails?.length ? input.emails : leads.slice(0, input.audience_count || 10).map((lead) => lead.email); return { id, account_id: input.account_id, account_ids: input.account_ids || [input.account_id], name: input.name, subject: input.subject, body: input.body, status: "scheduled", paused_reason: "", resume_at: "", start_at: input.start_at, daily_limit: input.daily_limit || 30, delay_min_s: input.delay_min_s || 180, delay_max_s: input.delay_max_s || 300, ai_personalize: !!input.ai_personalize, ai_compose: !!input.ai_compose, ai_signature: input.ai_signature || "", audience_source: input.audience_source || "leads", sender_profile: input.sender_profile || "", created_at: now(), updated_at: now(), pending: recipients.length, sent: 0, failed: 0, skipped: 0, replied: 0, bounced: 0, account_email: account.email, account_emails: [account.email], step0_sent: 0, step0_pending: recipients.length, step0_total: recipients.length, followup_count: input.followups?.length || 0, sends: recipients.map((email, index) => ({ id: id * 100 + index, email, step: 0, state: "pending", subject: input.subject, sent_at: "", not_before: input.start_at, attempts: 0, error: "", account_id: account.id, sender_email: account.email, opened_at: "", opened_count: 0, replied_at: "" })), followups: (input.followups || []).map((followup, index) => ({ ...followup, step: index + 1 })) }; }

/** Requests not covered by a fixture fail explicitly; no API can fall through. */
async function previewRequest(url: URL, method: string, body: Record<string, any>): Promise<Response> {
  const path = url.pathname.replace(/^\/api(?:\/v1)?/, "");
  const params = url.searchParams;
  if (path === "/health") return json({ status: "ok", version: "local-design-preview" });
  if (path === "/auth/mode") return json({ auth_enabled: true, tenant_mode: false });
  if (path === "/auth/me") return json({ user_id: DEMO_USER.id, ...DEMO_USER });
  if (path === "/auth/tenants") return json([]);
  if (path === "/auth/logout" || path === "/auth/reset-password") return json({ success: true });
  if (path === "/gmail/mode" || path === "/admin/gmail-inbox-mode") return json({ inbox_enabled: true, export_enabled: true });
  if (path === "/admin/auth-mode") return json({ auth_enabled: true });
  if (path === "/leads/research-availability") return json({ enabled: aiEnabled });
  if (path === "/admin/ai-research") return json({ enabled: aiEnabled });
  if (/^\/admin\/ai-research\/(enable|disable)$/.test(path)) { aiEnabled = path.endsWith("enable"); return json({ enabled: aiEnabled }); }

  if (path === "/leads" && method === "GET") { const rows = filterLeads(params); return json(page(rows, params), 200, { "X-Total-Count": String(rows.length) }); }
  if (path === "/leads/tags") { const counts: Record<string, number> = {}; leads.forEach((lead) => lead.tags.forEach((tag) => { counts[tag] = (counts[tag] || 0) + 1; })); return json(Object.entries(counts).map(([tag, count]) => ({ tag, count }))); }
  if (path === "/leads/sources") return json([...new Set(leads.map((lead) => lead.source))]);
  if (path === "/leads/dates") return json([...new Set(leads.map((lead) => lead.created_at))].sort().reverse());
  if (path === "/leads/folders") { if (method === "POST") { folderCatalog.add(String(body.name)); return json({ name: body.name, count: 0, created_at: now(), created: true }); } return json(folderCounts()); }
  if (path === "/leads/campaign-usage") { const all = new URLSearchParams(params); all.set("folder", "*"); const rows = filterLeads(all); const details: Record<string, unknown> = {}; let sent = 0; rows.forEach((lead) => { const campaign = campaignList.find((campaign) => campaign.sends.some((send) => send.email === lead.email)); const send = campaign?.sends.find((send) => send.email === lead.email); if (campaign && send) { if (send.state === "sent") sent++; details[lead.email] = { status: send.state === "sent" ? "sent" : "unsent", campaign_id: campaign.id, campaign_name: campaign.name, send_state: send.state }; } }); return json({ total: rows.length, sent, unsent: rows.length - sent, available: rows.filter((lead) => !details[lead.email]).length, campaigns: campaignList.map((campaign) => ({ id: campaign.id, name: campaign.name, sent: campaign.sent, unsent: campaign.pending })), details }); }
  if (path === "/leads/organize/bulk") { const emails = body.emails || []; leads = leads.map((lead) => emails.includes(lead.email) ? { ...lead, folder: body.folder ?? lead.folder, tags: [...new Set([...lead.tags, ...(body.add_tags || [])])] } : lead); if (body.folder) folderCatalog.add(body.folder); return json({ requested: emails.length, updated: emails.length, failed: [], skipped_in_campaign: [] }); }
  if (path === "/leads/organize/rename") { if (body.kind === "folder") { leads.forEach((lead) => { if (lead.folder === body.from_) lead.folder = body.to; }); folderCatalog.delete(body.from_); folderCatalog.add(body.to); } else { leads.forEach((lead) => { lead.tags = lead.tags.map((tag) => tag === body.from_ ? body.to : tag); }); } return json({ updated: leads.length }); }
  if (path === "/leads/organize/clear") { leads.forEach((lead) => { if (body.kind === "folder" && lead.folder === body.value) lead.folder = ""; if (body.kind === "tag") lead.tags = lead.tags.filter((tag) => tag !== body.value); }); if (body.kind === "folder") folderCatalog.delete(body.value); return json({ updated: leads.length }); }
  if (path === "/leads/export.csv") { const rows = filterLeads(params); return new Response("company,email,phone\n" + rows.map((lead) => `"${lead.company}",${lead.email},${lead.phone}`).join("\n"), { headers: { "Content-Type": "text/csv" } }); }
  if (path === "/leads/imports" || path === "/leads/imports/quota") return method === "GET" ? json(path.endsWith("quota") ? { day_utc: day(), limit: 100, used: 0, remaining: 100 } : []) : error("file imports are not performed by the design preview.", 422);
  if (path === "/leads/clear-junk") return json({ deleted: 0 });
  if (path === "/leads/jobs") { if (method === "POST") { const result = leads.slice(0, Math.min(10, Number(body.target_emails || 10))); const job: Job = { ...jobs[0], id: `preview-run-${jobs.length + 1}`, query: body as Job["query"], created_at: now(), updated_at: now(), results: result.map((lead) => ({ email: lead.email, domain: lead.domain, company: lead.company, person: lead.person, bound: lead.bound, score: lead.score, recommendation: lead.recommendation, intent: lead.intent, timing: lead.timing })), working_leads: result.length, leads_found: result.length }; jobs.unshift(job); return json(job); } return json(jobs); }
  const jobMatch = path.match(/^\/leads\/jobs\/([^/]+)(?:\/(cancel|pause|resume))?$/);
  if (jobMatch) { const job = jobs.find((item) => item.id === decodeURIComponent(jobMatch[1])); if (!job) return error("sample run was not found."); if (jobMatch[2]) job.state = jobMatch[2] === "pause" ? "paused" : jobMatch[2] === "cancel" ? "cancelled" : "completed"; return json(job); }
  const leadMatch = path.match(/^\/leads\/([^/]+)(?:\/(crm|organize|refresh))?$/);
  if (leadMatch) { const email = decodeURIComponent(leadMatch[1]); const lead = leads.find((item) => item.email === email); if (!lead) return error("sample company was not found."); if (leadMatch[2] === "crm") { const state = crm.get(email) || { crm_status: lead.crm_status, next_action: lead.next_action, events: [{ id: 1, kind: "researched", detail: "Sample company research saved", user_id: DEMO_USER.id, username: DEMO_USER.username, created_at: timestamp(2) }] }; if (method !== "GET") { if (body.status) state.crm_status = lead.crm_status = body.status; if (body.next_action !== undefined) state.next_action = lead.next_action = body.next_action; state.events.unshift({ id: state.events.length + 1, kind: body.note ? "note" : "updated", detail: body.note || body.next_action || body.status || "Sample record updated", user_id: DEMO_USER.id, username: DEMO_USER.username, created_at: now() }); crm.set(email, state); } return json(state); } if (leadMatch[2] === "organize") { lead.folder = body.folder || ""; lead.tags = body.tags || []; if (lead.folder) folderCatalog.add(lead.folder); return json(lead); } if (leadMatch[2] === "refresh") return error("live research is unavailable in the local design preview.", 422); if (method === "DELETE") { leads = leads.filter((item) => item.email !== email); return json({ deleted: true }); } return json(detailFor(lead)); }

  if (path === "/phones/stats") { const stateCounts: Record<string, number> = {}; const tradeCounts: Record<string, number> = {}; availablePhones.forEach((phone) => { stateCounts[phone.state] = (stateCounts[phone.state] || 0) + 1; tradeCounts[phone.trade] = (tradeCounts[phone.trade] || 0) + 1; }); return json({ total: allPhones.length, claimed: phoneSheet.length + savedPhones.length, unclaimed: availablePhones.length, by_trade: tradeCounts, by_state: stateCounts, mine: phoneSheet.length, eligible_states: Object.keys(stateCounts), servable_by_state: stateCounts, servable_total: availablePhones.length, daily_limit: 100, daily_used: phoneSheet.length + savedPhones.length, daily_remaining: 100 - phoneSheet.length - savedPhones.length }); }
  if (path === "/phones/leads") return json(phoneSheet.filter((phone) => !params.get("state") || params.get("state") === phone.state));
  if (path === "/phones/saved") return json(savedPhones.filter((phone) => !params.get("kind") || params.get("kind") === phone.kind));
  if (path === "/phones/activity/days") return json([...new Set(phoneEvents.map((event) => event.created_at.slice(0, 10)))]);
  if (path === "/phones/activity") return json(phoneActivity(params.get("date") || day()));
  if (path === "/phones/search") { const stateCode = locations.find((location) => location.name === body.state || location.state === body.state)?.state || body.state; const selected = availablePhones.filter((phone) => !stateCode || stateCode === phone.state).slice(0, Number(body.target || body.target_phones || body.quantity || 25)); availablePhones = availablePhones.filter((phone) => !selected.includes(phone)); phoneSheet.push(...selected); return json({ leads: selected, served_from_pool: selected.length, fetched_live: 0, stocked_new: 0, banked_other_trade: 0, dropped_bad_phone: 0, coverage: ["Fictional local preview inventory"], reason: selected.length ? "Sample phone rows added to this browser’s sheet." : "No sample numbers remain for this state. Try another state." }); }
  const phoneMatch = path.match(/^\/phones\/(leads|saved)\/(\d+)(?:\/(lead|store|note|voicemail|event))?$/);
  if (phoneMatch) { const id = Number(phoneMatch[2]); const phone = phoneMatch[1] === "leads" ? phoneSheet.find((item) => item.id === id) : savedPhones.find((item) => item.id === id); if (!phone) return error("sample phone record was not found."); const action = phoneMatch[3]; if (action === "event") return json({ id: recordPhone(phone, body.action).id }); if (action === "note") { const saved = savedPhones.find((item) => item.id === id); if (saved) saved.note = String(body.note || ""); return json({ ok: true, saved_id: id, retired: false }); } if (action === "voicemail") { recordPhone(phone, "voicemail"); if ("voicemail_count" in phone) phone.voicemail_count++; phoneSheet = phoneSheet.filter((item) => item.id !== id); return json({ retired: false, voicemail_count: "voicemail_count" in phone ? phone.voicemail_count : 1, park_days: 14 }); } if (action === "lead" || action === "store") { const saved: PhoneSaved = { ...phone, id: Math.max(100, ...savedPhones.map((item) => item.id)) + 1, kind: action === "lead" ? "lead" : "contact", note: "", created_at: now(), updated_at: now() }; savedPhones.push(saved); phoneSheet = phoneSheet.filter((item) => item.id !== id); if (action === "lead") recordPhone(phone, "lead"); return json({ saved_id: saved.id, retired: action === "lead" }); } if (method === "DELETE") { savedPhones = savedPhones.filter((item) => item.id !== id); return json({ ok: true }); } }
  if (path === "/linkedin/stats") return json({ total: 14, claimed: 8, unclaimed: 6, mine: 8, by_trade: { "General Contractors": 8 } });
  if (path === "/linkedin/leads" || path === "/linkedin/search") { const rows = leads.filter((lead) => lead.bound).slice(0, 8).map((lead, index) => ({ id: index + 1, person_name: lead.person, role: lead.role, linkedin_url: lead.linkedin, company_name: lead.company, domain: lead.domain, trade: trades[index % trades.length], city: locations[index % locations.length].city, state: locations[index % locations.length].state, source: "Sample company research", source_email: lead.email })); return json(path.endsWith("search") ? { leads: rows, served_from_pool: rows.length, reason: "Fictional profile rows for the local preview." } : rows); }

  if (path === "/email-accounts") return json(accounts);
  if (path === "/email-accounts/google/status") return json({ configured: false });
  if (path === "/email-accounts/smtp") { const account: EmailAccount = { id: Math.max(0, ...accounts.map((item) => item.id)) + 1, provider: "smtp", email: "sample-new-account@estimating-team.test", display_name: "Sample SMTP account", status: "connected", scopes: "", created_at: now() }; accounts.push(account); return json(account); }
  const accountMatch = path.match(/^\/email-accounts\/(\d+)(?:\/(send-test))?$/);
  if (accountMatch) { const account = accounts.find((item) => item.id === Number(accountMatch[1])); if (!account) return error("sample sending account was not found."); if (accountMatch[2]) return error("sending is disabled. No test email was sent; you can review campaign and message drafts here.", 409); if (method === "GET") return json(account); if (method === "DELETE") { accounts = accounts.filter((item) => item !== account); return json({ disconnected: true }); } return error("that sample account action is unavailable."); }
  if (path === "/gmail/messages") { let rows = messages.filter((message) => !params.get("q") || [message.subject, message.from, message.snippet].join(" ").toLowerCase().includes(params.get("q")!.toLowerCase())); if (params.get("folder") === "starred") rows = rows.filter((message) => message.starred); if (params.get("folder") === "sent") rows = rows.filter((message) => message.id === "preview-message-5"); if (params.get("folder") === "trash" || params.get("folder") === "spam") rows = []; return json({ messages: rows, next_page_token: "", total_estimate: rows.length }); }
  const messageMatch = path.match(/^\/gmail\/messages\/([^/]+)(?:\/(modify))?$/);
  if (messageMatch) {
    const id = decodeURIComponent(messageMatch[1]);
    const message = messageBodies.get(id);
    if (!message) return error("sample message was not found.");
    if (messageMatch[2]) {
      const add: string[] = body.add_labels || [];
      const remove: string[] = body.remove_labels || [];
      message.labels = [...new Set([...message.labels.filter((label) => !remove.includes(label)), ...add])];
      message.unread = message.labels.includes("UNREAD");
      message.starred = message.labels.includes("STARRED");
      messages = messages.map((row) => row.id === id ? { ...row, unread: message.unread, starred: message.starred } : row).filter((row) => row.id !== id || !add.includes("TRASH"));
      return json({ id, modified: true });
    }
    message.labels = message.labels.filter((label) => label !== "UNREAD");
    message.unread = false;
    messages = messages.map((row) => row.id === id ? { ...row, unread: false } : row);
    return json(message);
  }
  if (path === "/gmail/send") return error("sending is disabled. Your message has not been sent; the editor remains available for review.", 409);
  if (path === "/gmail/export/addresses.xlsx") return error("mailbox address exports are unavailable. This preview contains fictional .test addresses only.", 422);

  if (path === "/campaigns/sending-status" || path === "/admin/campaign-sending") return json({ paused: sendingPaused, reason: sendingPaused ? "user" : "" });
  if (path === "/admin/campaign-sending/pause" || path === "/admin/campaign-sending/resume") { sendingPaused = path.endsWith("pause"); return json({ paused: sendingPaused }); }
  if (path === "/campaigns") { if (method === "POST") { const campaign = sampleCampaign(body as CampaignCreateInput); campaignList.unshift(campaign); return json({ campaign, excluded: 0 }); } return json({ campaigns: campaignList }); }
  if (path === "/campaigns/available-leads") { const count = Number(params.get("count") || 10); const recipients = leads.filter((lead) => !params.get("folder") || lead.folder === params.get("folder")).slice(0, count).map((lead) => lead.email); return json({ emails: recipients, count: recipients.length, requested: count }); }
  if (path === "/campaigns/recipient-status") return json({ queued: campaignList.flatMap((campaign) => campaign.sends.filter((send) => send.state === "pending").map((send) => send.email)), emailed: campaignList.flatMap((campaign) => campaign.sends.filter((send) => send.state === "sent").map((send) => send.email)) });
  if (path === "/campaigns/activity") return json({ rows: page(activityRows(), params) });
  if (path === "/campaigns/activity/explore") { let rows = activityRows(); if (params.get("view") === "replied") rows = rows.filter((row) => row.replied_at); if (params.get("view") === "bounced") rows = []; if (params.get("view") === "followup") rows = rows.filter((row) => row.step > 0); if (params.get("campaign_id")) rows = rows.filter((row) => row.campaign_id === Number(params.get("campaign_id"))); if (params.get("account_id")) rows = rows.filter((row) => row.account_id === Number(params.get("account_id"))); if (params.get("email")) rows = rows.filter((row) => row.email.includes(params.get("email")!)); if (params.get("from_date")) rows = rows.filter((row) => row.event_at.slice(0, 10) >= params.get("from_date")!); if (params.get("to_date")) rows = rows.filter((row) => row.event_at.slice(0, 10) <= params.get("to_date")!); const dates = [...new Set(rows.map((row) => row.event_at.slice(0, 10)))].sort().reverse(); return json({ rows: page(rows, params), total: rows.length, first_date: dates[dates.length - 1] || day(), by_date: dates.map((date) => ({ date, count: rows.filter((row) => row.event_at.startsWith(date)).length })), by_account: accounts.map((account) => ({ account_id: account.id, account_email: account.email, count: rows.filter((row) => row.account_id === account.id).length })) }); }
  const activityMatch = path.match(/^\/campaigns\/activity\/(\d+)\/(timeline|reply)$/);
  if (activityMatch) { const campaign = campaignList.find((item) => item.sends.some((send) => send.id === Number(activityMatch[1]))); const send = campaign?.sends.find((item) => item.id === Number(activityMatch[1])); if (!send || !campaign) return error("sample recipient activity was not found."); if (activityMatch[2] === "reply") return json({ email: send.email, subject: `Re: ${send.subject}`, date: send.replied_at, text: "Thanks for reaching out. We have a commercial renovation coming up. Can we arrange a call to discuss the scope?\n\nThis is fictional preview content.", account_email: campaign.account_email, found: !!send.replied_at }); return json({ campaign_id: campaign.id, campaign_name: campaign.name, email: send.email, sends: campaign.sends.filter((item) => item.email === send.email).map((item) => ({ send_id: item.id, step: item.step, state: item.state, subject: item.subject, sent_at: item.sent_at, not_before: item.not_before, error: item.error, account_id: item.account_id, account_email: campaign.account_email, body: campaign.body })), reply: send.replied_at ? { received_at: send.replied_at, subject: `Re: ${send.subject}` } : null, bounce: null }); }
  if (path === "/campaigns/test-send") return error("sending is disabled. No test email was sent; your campaign draft remains available for review.", 409);
  if (path === "/campaigns/spam-check") return json({ score: 0, level: "low", findings: [], summary: "Preview only: no AI or deliverability analysis was performed.", method: "preview", categories: {} });
  if (path === "/campaigns/spam-improve") return json({ subject: body.subject, body: body.body, method: "preview", notes: ["Preview only: original text retained; no AI request was made."] });
  if (path === "/campaigns/retry-all-failed") return json({ retried: 0 });
  if (path === "/campaigns/import-emails") return error("file imports are unavailable in the design preview.", 422);
  if (/^\/campaigns\/\d+\/sends\/\d+\/retry$/.test(path)) return json({ id: Number(path.split("/")[2]), send_id: Number(path.split("/")[4]), retried: 0 });
  const campaignMatch = path.match(/^\/campaigns\/(\d+)(?:\/(pause|resume|continue-now|retry-failed|bounces))?$/);
  if (campaignMatch) { const campaign = campaignList.find((item) => item.id === Number(campaignMatch[1])); if (!campaign) return error("sample campaign was not found."); const action = campaignMatch[2]; if (action === "bounces") return json([]); if (action === "retry-failed") return json({ id: campaign.id, retried: 0 }); if (action) { campaign.status = action === "pause" ? "paused" : "running"; campaign.paused_reason = action === "pause" ? "user" : ""; return json({ id: campaign.id, status: campaign.status, message: "Sample campaign updated in this browser." }); } if (method === "DELETE") { campaignList = campaignList.filter((item) => item !== campaign); return json({ id: campaign.id, deleted: true }); } if (method === "PUT") { Object.assign(campaign, body, { updated_at: now() }); if (body.followups) campaign.followups = body.followups.map((followup: CampaignFollowup, index: number) => ({ ...followup, step: index + 1 })); } return json(campaign); }

  if (path === "/admin/dashboard") return json({ generated_at: now(), database_path: "Fictional browser preview", dossiers_total: leads.length, recommendations: { contact_now: leads.filter((lead) => lead.recommendation === "contact_now").length, nurture: leads.filter((lead) => lead.recommendation === "nurture").length, skip: leads.filter((lead) => lead.recommendation === "skip").length }, pending: { active: 8, dead: 2 }, jobs: { completed: jobs.length, failed: 0 }, risks: { source_errors: 0, missing_evidence: 2, unbound_contacts: leads.filter((lead) => !lead.bound).length, missing_company: 0 }, recent_jobs: jobs });
  if (path === "/admin/keys") return json({ keys: [{ name: "AI_API_KEY", configured: false, masked: "Not used in preview" }, { name: "SEARXNG_URL", configured: false, masked: "Not used in preview" }], provider: "local-preview", base_url: "", model: "Sample data only", searxng_url: "", env: "local preview", overlay_path: "Browser memory", applies_after_restart: false });
  if (path === "/admin/config") return json({ ok: true });
  if (path === "/admin/deleted") return json({ total: 0, deleted: [] });
  if (path === "/admin/cache/pending") return json({ total: 8, active: 8, dead: 0, rows: leads.slice(0, 8).map((lead) => ({ email: lead.email, location: lead.source, dead: false, attempted_at: timestamp(1), attempt_count: 1 })) });
  if (path === "/admin/cache/search") return json({ path: "Fictional browser preview", search_rows: 12, extract_rows: 24, search_ttl_days: 7, extract_ttl_days: 14, hit_rate: .75, top_queries: jobs.map((job) => ({ query: `${job.query.trade} ${job.query.location}`, max_results: 10, fetched_at: job.created_at })) });
  if (path === "/admin/cache/purge-search") return json({ deleted: 12 });
  if (path === "/admin/leads/visibility") return json({ total: leads.length, hidden: 0, by_date: [...new Set(leads.map((lead) => lead.created_at))].sort().reverse().map((date) => ({ date, total: leads.filter((lead) => lead.created_at === date).length, hidden: 0 })) });
  if (/^\/admin\/leads\/(hide|show|delete|assign)$/.test(path)) return json({ affected: 0, emails: [] });
  if (path === "/admin/users") { if (method === "POST") { const user = { ...users[1], id: `preview-user-${users.length + 1}`, username: String(body.username), name: String(body.name || body.username), email: String(body.email || "new@estimating-team.test"), created_at: now(), phone_daily_used: 0 }; users.push(user); tenants[0].member_count = users.length; return json(user); } return json({ users, total: users.length }); }
  if (path === "/admin/tenants") { if (method === "POST") { const tenant = { id: `preview-team-${tenants.length + 1}`, name: String(body.name), member_count: 0 }; tenants.push(tenant); return json(tenant); } return json(tenants); }
  if (/^\/admin\/tenants\/[^/]+\/members(?:\/[^/]+)?$/.test(path)) return json(method === "GET" ? users.map((user, index) => ({ user_id: user.id, username: user.username, role: index ? "member" : "owner", status: "active" })) : { ok: true });
  if (path === "/admin/activity") return json({ total: 3, activity: users.map((user, index) => ({ id: index + 1, user_id: user.id, username: user.username, action: ["login", "phone_search", "research"][index], detail: "Sample workspace activity", created_at: timestamp(0, 10 + index) })) });
  const userMatch = path.match(/^\/admin\/users\/([^/]+)(?:\/(phone-limit|import-limit|password|permissions|leads-summary))?$/);
  if (userMatch) { const user = users.find((item) => item.id === decodeURIComponent(userMatch[1])); if (!user) return error("sample user was not found."); const action = userMatch[2]; if (action === "leads-summary") return json({ user_id: user.id, username: user.username, folders: Object.fromEntries(folderCounts().folders.map((folder) => [folder.name, folder.count])), unfiled: folderCounts().unfiled, total: leads.length, dates: [...new Set(leads.map((lead) => lead.created_at))] }); if (action === "phone-limit") { user.phone_daily_limit = Number(body.daily_limit); return json({ user_id: user.id, daily_limit: user.phone_daily_limit }); } if (action === "import-limit") { user.import_daily_limit = Number(body.daily_limit); return json({ user_id: user.id, daily_limit: user.import_daily_limit }); } if (action === "permissions") { user.admin_permissions = body.permissions || []; return json(user); } if (action === "password") return json({ success: true, username: user.username }); if (method === "DELETE") { users.splice(users.indexOf(user), 1); return json({ success: true, username: user.username }); } }
  if (path === "/admin/harvester/lane" || path === "/admin/harvester/control") return json({ mode: body.mode || "both", repeat: body.repeat || "day", phone_min: body.phone_min || 5, email_min: body.email_min || 5, phone_first: true, started_at: timestamp(0), effective_mode: "both", in_phone_slot: false, cycle_s: 600, position_s: 120, seconds_to_switch: 180, next_switch_at: timestamp(0, 18), one_time_done: false, harvester_enabled: false, control_mode: "off", worker_online: false, interval_s: 30, notes: ["No research workers run in the local design preview."] });
  if (path === "/admin/phones/wrong" || path === "/admin/phones/wrong/page") return json(path.endsWith("page") ? { total: 0, rows: [] } : []);
  if (path === "/admin/phones/claims-report") return json({ total_claims: phoneSheet.length, total_hidden: 0, by_user: [{ user_id: DEMO_USER.id, username: DEMO_USER.username, total: phoneSheet.length, visible: phoneSheet.length, hidden: 0, first_claimed: timestamp(1), last_claimed: now() }] });
  return error(`no sample fixture exists for ${method} ${path}. The request was blocked, and nothing was sent to a server.`);
}

let installed = false;
export function installPreviewApi() {
  if (installed || !import.meta.env.DEV || !["localhost", "127.0.0.1", "::1"].includes(location.hostname)) return;
  installed = true;
  document.addEventListener("click", (event) => {
    const anchor = (event.target instanceof Element ? event.target.closest("a[href]") : null) as HTMLAnchorElement | null;
    if (!anchor) return;
    const target = new URL(anchor.href, location.origin);
    if (target.origin === location.origin && !target.pathname.startsWith("/api")) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    let notice = document.getElementById("local-preview-link-notice");
    if (!notice) {
      notice = document.createElement("div");
      notice.id = "local-preview-link-notice";
      notice.setAttribute("role", "status");
      notice.style.cssText = "position:fixed;right:20px;bottom:20px;z-index:1000;max-width:360px;padding:14px 18px;border:1px solid #d8d0f0;border-radius:10px;background:#fff;color:#3f3670;font:13px/1.6 sans-serif;box-shadow:0 5px 20px #25214722";
      document.body.appendChild(notice);
    }
    notice.textContent = "Local preview: calling apps, external pages and account connections are disabled. These records are fictional.";
    window.setTimeout(() => notice?.remove(), 6000);
  }, true);
  const nativeFetch = window.fetch.bind(window);
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const url = new URL(raw, window.location.origin);
    const method = (init?.method || (input instanceof Request ? input.method : "GET")).toUpperCase();
    const localAsset = url.origin === window.location.origin && (/^\/(assets|src|@vite|node_modules)\//.test(url.pathname) || /\.(css|js|ts|tsx|svg|ico|png|jpe?g|webp|woff2?|map)$/.test(url.pathname));
    if (localAsset && !url.pathname.startsWith("/api")) return nativeFetch(input, init);
    if (!url.pathname.startsWith("/api") && url.pathname !== "/health") return error("external network requests are disabled in the design preview.", 403);
    let body: Record<string, any> = {};
    try {
      if (typeof init?.body === "string") body = JSON.parse(init.body);
      else if (input instanceof Request && method !== "GET" && method !== "HEAD") body = await input.clone().json();
    } catch { return error("this sample action does not accept that request body.", 422); }
    return previewRequest(url, method, body);
  };
}

export function PreviewAuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<AuthUser | null>(() => ["/login", "/signup", "/reset-password", "/admin4269"].includes(location.pathname) ? null : DEMO_USER);
  const login = useCallback(async (username: string, _password: string) => { queryClient.clear(); setUser({ ...DEMO_USER, username: username || DEMO_USER.username, is_admin: username === "admin4269", is_platform_admin: username === "admin4269" }); }, [queryClient]);
  const signup = useCallback(async (username: string, _email: string, _password: string, name = "", category: "emails" | "phones" | "both" = "both") => { queryClient.clear(); setUser({ ...DEMO_USER, id: "preview-new-user", username, name: name || username, category, is_admin: false, is_platform_admin: false, admin_permissions: [] }); }, [queryClient]);
  const logout = useCallback(async () => { queryClient.clear(); setUser(null); }, [queryClient]);
  const value = useMemo<AuthState>(() => ({ user, token: user ? "local-design-preview-session" : null, loading: false, authEnabled: true, tenantMode: false, tenants: [], activeTenantId: "", tenantError: "", sessionError: "", retrySession: () => undefined, switchTenant: () => undefined, login, signup, logout, resetPassword: async () => undefined }), [user, login, signup, logout]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
