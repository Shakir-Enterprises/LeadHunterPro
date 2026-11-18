import type { Campaign, EmailAccount } from "../types";

// Authorization scopes accepted by Gmail users.messages.send:
// https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/send
// The backend returns the original space-separated OAuth scope URLs. Short
// names also support existing preview/legacy account representations.
const GMAIL_SEND_SCOPES = new Set([
  "gmail.send", "https://www.googleapis.com/auth/gmail.send",
  "gmail.compose", "https://www.googleapis.com/auth/gmail.compose",
  "gmail.modify", "https://www.googleapis.com/auth/gmail.modify",
  "https://mail.google.com/",
]);

export function canSendFromAccount(account: Pick<EmailAccount, "provider" | "status" | "scopes"> | null | undefined): boolean {
  if (account?.status !== "connected") return false;
  if (account.provider === "smtp") return true;
  if (account.provider !== "google") return false;
  return (account.scopes || "").split(/\s+/).some((scope) => GMAIL_SEND_SCOPES.has(scope));
}

/** Campaign outputs may include the primary in account_ids; older outputs may
 * not. Any valid fallback sender keeps an existing campaign operable. */
export function canSendCampaign(campaign: Pick<Campaign, "account_id" | "account_ids">, accounts: ReadonlyArray<Pick<EmailAccount, "id" | "provider" | "status" | "scopes">>): boolean {
  const ids = new Set([campaign.account_id, ...(campaign.account_ids || [])]);
  return accounts.some((account) => ids.has(account.id) && canSendFromAccount(account));
}
