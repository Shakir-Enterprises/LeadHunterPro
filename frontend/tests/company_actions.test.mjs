import assert from "node:assert/strict";
import test from "node:test";
import { combineCsvExports, exportEmailBatches, organizeSelection } from "../src/lib/companyActions.ts";

test("CSV batches retain quoted multiline fields and insert missing row separators", () => {
  const combined = combineCsvExports([
    '\uFEFFemail,note\r\na@example.com,"First line\nsecond line"',
    'email,note\r\nb@example.com,"Quoted ""note"""\r\n',
    'email,note\r\n',
  ]);
  assert.equal(combined, 'email,note\r\na@example.com,"First line\nsecond line"\nb@example.com,"Quoted ""note"""\r\n');
  assert.equal(combineCsvExports(["email,note", "email,note\nb@example.com,Note"]), "email,note\nb@example.com,Note");
});

test("missing bulk route preserves current metadata and records exact partial failures", async () => {
  const calls = [];
  let bulkCalls = 0;
  const result = await organizeSelection({
    emails: ["a@example.com", "b@example.com", "a@example.com"],
    addTags: ["New", "Existing"], onlyAvailable: false,
    bulk: async () => { bulkCalls++; throw Object.assign(new Error("Not found"), { status: 404 }); },
    metadata: async email => ({ folder: email[0] === "a" ? "West" : "East", tags: ["Existing"] }),
    organize: async (email, metadata) => { calls.push({ email, metadata }); if (email.startsWith("b")) throw new Error("Update denied"); },
    campaignRecipients: async () => { throw new Error("Availability guard should not run"); },
  });
  assert.equal(bulkCalls, 1);
  assert.equal(result.updated, 1);
  assert.equal(result.usedFallback, true);
  assert.deepEqual(result.failed, [{ email: "b@example.com", message: "Update denied" }]);
  assert.deepEqual(calls.find(row => row.email === "a@example.com").metadata, { folder: "West", tags: ["Existing", "New"] });
});

test("available-only fallback skips queued and sent recipients and fails closed without the guard", async () => {
  const calls = [];
  const input = {
    emails: ["a@example.com", "b@example.com", "c@example.com"], folder: "Hot", addTags: [], onlyAvailable: true,
    bulk: async () => { throw Object.assign(new Error("Unsupported"), { status: 405 }); },
    metadata: async () => ({ folder: "West", tags: ["Existing"] }),
    organize: async email => { calls.push(email); },
    campaignRecipients: async () => ({ queued: ["A@example.com"], emailed: ["b@example.com"] }),
  };
  const result = await organizeSelection(input);
  assert.deepEqual(result.skipped.sort(), ["a@example.com", "b@example.com"]);
  assert.deepEqual(calls, ["c@example.com"]);
  const unavailable = await organizeSelection({ ...input, campaignRecipients: async () => { throw new Error("Guard unavailable"); } });
  assert.equal(unavailable.failed.length, 3);
  assert.match(unavailable.failed[0].message, /Guard unavailable/);
  assert.deepEqual(calls, ["c@example.com"]);
});

test("export batches keep encoded email queries below proxy request-line limits", () => {
  const emails = Array.from({ length: 700 }, (_, index) => `construction+${index}@a-long-business-domain.example.com`);
  const batches = exportEmailBatches(emails);
  assert.deepEqual(batches.flat(), emails);
  assert.ok(batches.length > 1);
  for (const batch of batches) assert.ok(new URLSearchParams({ emails: batch.join(",") }).toString().length < 3600);
});

test("failed availability guard keeps earlier successful bulk counts", async () => {
  const emails = Array.from({ length: 503 }, (_, index) => `${index}@example.com`);
  let bulkCalls = 0;
  const result = await organizeSelection({
    emails, addTags: [], onlyAvailable: true,
    bulk: async () => { if (++bulkCalls === 1) return { updated: 500, skipped_in_campaign: [], failed: [] }; throw Object.assign(new Error("Not found"), { status: 404 }); },
    metadata: async () => { throw new Error("No metadata should be requested"); },
    organize: async () => { throw new Error("No fallback mutation should run"); },
    campaignRecipients: async () => { throw new Error("Guard unavailable"); },
  });
  assert.equal(result.updated, 500);
  assert.deepEqual(result.failed.map(row => row.email), emails.slice(500));
});

test("ordinary bulk errors do not trigger one-row mutations", async () => {
  let mutations = 0;
  const result = await organizeSelection({
    emails: ["a@example.com"], addTags: [], onlyAvailable: false,
    bulk: async () => { throw Object.assign(new Error("Permission denied"), { status: 403 }); },
    metadata: async () => { mutations++; return { folder: "", tags: [] }; },
    organize: async () => { mutations++; }, campaignRecipients: async () => ({ queued: [], emailed: [] }),
  });
  assert.equal(mutations, 0);
  assert.equal(result.usedFallback, false);
  assert.deepEqual(result.failed, [{ email: "a@example.com", message: "Permission denied" }]);
});

test("bulk fallback processes beyond a batch boundary with at most four row requests", async () => {
  const emails = Array.from({ length: 503 }, (_, index) => `${index}@example.com`);
  let active = 0, peak = 0, bulkCalls = 0, lastProgress = 0;
  const saved = [];
  const result = await organizeSelection({
    emails, addTags: [], onlyAvailable: false,
    bulk: async () => { bulkCalls++; throw Object.assign(new Error("Not found"), { status: 404 }); },
    metadata: async () => ({ folder: "", tags: [] }),
    organize: async email => { peak = Math.max(peak, ++active); await new Promise(resolve => setTimeout(resolve, 0)); saved.push(email); active--; },
    campaignRecipients: async () => ({ queued: [], emailed: [] }),
    progress: completed => { lastProgress = completed; },
  });
  assert.equal(result.updated, 503);
  assert.equal(new Set(saved).size, 503);
  assert.equal(lastProgress, 503);
  assert.equal(bulkCalls, 1);
  assert.ok(peak <= 4);
});
