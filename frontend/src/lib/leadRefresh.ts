const ACTIVE_STATUSES = new Set(["queued", "running", "waiting_quota"]);
const KNOWN_STATUSES = new Set([...ACTIVE_STATUSES, "paused", "completed", "cancelled", "failed"]);

export function isLeadRefreshActive(status?: string): boolean {
  return ACTIVE_STATUSES.has(status || "");
}

export function shouldPollLeadRefresh(status?: string): boolean {
  return isLeadRefreshActive(status) || status === "paused";
}

export function isLeadRefreshStatusKnown(status?: string): boolean {
  return KNOWN_STATUSES.has(status || "");
}

/** The current import worker finishes a failed refresh as completed + failed
 * rows. Also accept an explicit failed job response without treating it active. */
export function isLeadRefreshFailure(job: { status: string; failed: number } | undefined): boolean {
  return job?.status === "failed" || job?.status === "completed" && job.failed > 0;
}
