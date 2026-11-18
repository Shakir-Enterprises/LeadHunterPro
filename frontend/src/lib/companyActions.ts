export interface OrganizationMetadata { folder: string; tags: string[] }
export interface OrganizeBatchResult {
  updated: number;
  skipped_in_campaign: string[];
  failed: string[];
}
export interface OrganizationResult {
  updated: number;
  skipped: string[];
  failed: { email: string; message: string }[];
  usedFallback: boolean;
}

/** Preserve each company's existing tags when the server only supports one-row updates. */
export async function organizeSelection(input: {
  emails: string[];
  folder?: string;
  addTags: string[];
  onlyAvailable: boolean;
  bulk: (emails: string[]) => Promise<OrganizeBatchResult>;
  metadata: (email: string) => Promise<OrganizationMetadata>;
  organize: (email: string, metadata: OrganizationMetadata) => Promise<unknown>;
  campaignRecipients: () => Promise<{ queued: string[]; emailed: string[] }>;
  progress?: (completed: number, total: number) => void;
}): Promise<OrganizationResult> {
  const emails = [...new Set(input.emails)];
  const result: OrganizationResult = { updated: 0, skipped: [], failed: [], usedFallback: false };
  let unavailable = false;
  let unavailableRecipients: Set<string> | undefined;
  let completed = 0;
  for (let start = 0; start < emails.length; start += 500) {
    const batch = emails.slice(start, start + 500);
    if (!unavailable) {
      try {
        const response = await input.bulk(batch);
        result.updated += response.updated;
        result.skipped.push(...response.skipped_in_campaign);
        result.failed.push(...response.failed.map(email => ({ email, message: "The server could not update this company. Retry it." })));
        completed += batch.length;
        input.progress?.(completed, emails.length);
        continue;
      } catch (error) {
        const status = error && typeof error === "object" && "status" in error ? error.status : undefined;
        if (status !== 404 && status !== 405) {
          const message = error instanceof Error ? error.message : "The update failed. Retry it.";
          result.failed.push(...batch.map(email => ({ email, message })));
          completed += batch.length;
          input.progress?.(completed, emails.length);
          continue;
        }
        unavailable = true;
        result.usedFallback = true;
      }
    }
    if (input.onlyAvailable && !unavailableRecipients) {
      // Fail closed if the campaign guard cannot be refreshed.
      try {
        const recipients = await input.campaignRecipients();
        unavailableRecipients = new Set([...recipients.queued, ...recipients.emailed].map(email => email.toLowerCase()));
      } catch (error) {
        const message = `Campaign availability could not be verified: ${error instanceof Error ? error.message : "Try again."}`;
        result.failed.push(...emails.slice(start).map(email => ({ email, message })));
        input.progress?.(emails.length, emails.length);
        break;
      }
    }
    let cursor = 0;
    await Promise.all(Array.from({ length: Math.min(4, batch.length) }, async () => {
      while (cursor < batch.length) {
        const email = batch[cursor++];
        if (unavailableRecipients?.has(email.toLowerCase())) {
          result.skipped.push(email);
        } else {
          try {
            const current = await input.metadata(email);
            await input.organize(email, {
              folder: input.folder ?? current.folder,
              tags: [...new Set([...current.tags, ...input.addTags])],
            });
            result.updated++;
          } catch (error) {
            result.failed.push({ email, message: error instanceof Error ? error.message : "The update failed. Retry it." });
          }
        }
        input.progress?.(++completed, emails.length);
      }
    }));
  }
  return result;
}

/** Email lists travel in a GET query; leave room for the route and proxy headers. */
export function exportEmailBatches(emails: string[], maxEncodedLength = 3500): string[][] {
  const batches: string[][] = [];
  let batch: string[] = [];
  let length = 0;
  for (const email of emails) {
    const encodedLength = new URLSearchParams({ emails: email }).toString().length - "emails=".length;
    if (batch.length && length + 3 + encodedLength > maxEncodedLength) {
      batches.push(batch); batch = []; length = 0;
    }
    length += (batch.length ? 3 : 0) + encodedLength;
    batch.push(email);
  }
  if (batch.length) batches.push(batch);
  return batches;
}

/** Join batch exports without dropping rows or inserting a repeated CSV header. */
export function combineCsvExports(parts: string[]): string {
  return parts.reduce((combined, raw, index) => {
    const csv = raw.replace(/^\uFEFF/, "");
    const firstNewline = csv.indexOf("\n");
    const rows = index === 0 ? csv : firstNewline < 0 ? "" : csv.slice(firstNewline + 1);
    if (!rows) return combined;
    return combined + (combined && !combined.endsWith("\n") ? "\n" : "") + rows;
  }, "");
}
