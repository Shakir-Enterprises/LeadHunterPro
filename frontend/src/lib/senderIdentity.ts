import type { SenderProvenance } from "../types";

type Identity = SenderProvenance & { account_email?: string };

export function senderIdentity(row: Identity, planned = false): { label: string; detail: string } {
  const address = row.sender_email || row.account_email || "";
  const account = row.account_id > 0 ? `Account #${row.account_id}` : "";
  if (planned || row.sender_source === "planned_account") {
    return { label: address ? `Planned: ${address}` : "Planned sender unavailable", detail: account };
  }
  if (!address) {
    return {
      label: row.sender_deleted && account ? `Deleted account #${row.account_id}` : account || "Sender unknown",
      detail: "Sender email unavailable",
    };
  }
  const details = [account];
  if (row.sender_deleted) details.push("Disconnected");
  if (row.sender_source !== "send_snapshot") details.push("Historical email unverified");
  return { label: address, detail: details.filter(Boolean).join(" · ") };
}
