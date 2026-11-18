import type { GmailMessage } from "../types";

/** Preserve the supplied mailbox header, including its display name. */
export function replyRecipient(headers: Pick<GmailMessage["headers"], "from" | "reply-to">): string {
  return headers["reply-to"]?.trim() || headers.from;
}
