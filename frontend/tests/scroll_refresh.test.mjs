import assert from "node:assert/strict";
import test from "node:test";
import { leadListScrollTarget, rememberLeadListScroll } from "../src/lib/workspaceScroll.ts";
import { isLeadRefreshActive, isLeadRefreshFailure, shouldPollLeadRefresh } from "../src/lib/leadRefresh.ts";

test("dossier Back restores only its original filtered company list", () => {
  const source = { pathname: "/leads", search: "?folder=Texas&import_id=collection-1", key: "list-1" };
  rememberLeadListScroll(source, 940);
  assert.equal(leadListScrollTarget(source, "POP"), 940);
  assert.equal(leadListScrollTarget({ ...source, key: "back-link-1", state: { restoreLeadsScrollKey: "list-1" } }, "PUSH"), 940);
  assert.equal(leadListScrollTarget({ ...source, search: "?folder=California" }, "POP"), null);
  assert.equal(leadListScrollTarget({ ...source, pathname: "/history" }, "POP"), null);
});

test("fresh directory visits do not revive stale scroll, while repeated Back renders are idempotent", () => {
  const source = { pathname: "/leads", search: "?recommendation=nurture", key: "list-2" };
  rememberLeadListScroll(source, 520);
  assert.equal(leadListScrollTarget({ ...source, key: "new-directory-visit" }, "PUSH"), null);
  assert.equal(leadListScrollTarget({ ...source, key: "other-history-entry" }, "POP"), null);
  assert.equal(leadListScrollTarget(source, "POP"), 520);
  assert.equal(leadListScrollTarget(source, "POP"), 520);
});

test("completed, failed and cancelled refreshes stop polling; quota wait remains active", () => {
  for (const status of ["completed", "failed", "cancelled", "unknown", undefined]) {
    assert.equal(shouldPollLeadRefresh(status), false, status);
    assert.equal(isLeadRefreshActive(status), false, status);
  }
  for (const status of ["queued", "running", "waiting_quota"]) {
    assert.equal(shouldPollLeadRefresh(status), true, status);
    assert.equal(isLeadRefreshActive(status), true, status);
  }
  assert.equal(shouldPollLeadRefresh("paused"), true);
  assert.equal(isLeadRefreshActive("paused"), false);
});

test("refresh outcome handles actual completed-with-failed-row contract", () => {
  assert.equal(isLeadRefreshFailure({ status: "completed", failed: 1 }), true);
  assert.equal(isLeadRefreshFailure({ status: "failed", failed: 0 }), true);
  assert.equal(isLeadRefreshFailure({ status: "completed", failed: 0 }), false);
  assert.equal(isLeadRefreshFailure({ status: "running", failed: 1 }), false);
  assert.equal(isLeadRefreshFailure(undefined), false);
});
