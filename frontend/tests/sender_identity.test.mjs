import assert from "node:assert/strict";
import test from "node:test";
import { senderIdentity } from "../src/lib/senderIdentity.ts";

test("deleted actual sender 38 remains unknown despite campaign account 59", () => {
  assert.deepEqual(senderIdentity({ account_id: 38, sender_deleted: true, sender_source: "unknown" }), {
    label: "Deleted account #38", detail: "Sender email unavailable",
  });
});

test("captured email survives account deletion and remains distinguishable by account ID", () => {
  assert.deepEqual(senderIdentity({ account_id: 38, sender_email: "original@example.test", sender_source: "send_snapshot", sender_deleted: true }), {
    label: "original@example.test", detail: "Account #38 · Disconnected",
  });
});

test("current or disconnect account metadata is visibly weaker than a send snapshot", () => {
  for (const sender_source of ["current_account_metadata", "account_metadata_at_disconnect", undefined]) {
    assert.match(senderIdentity({ account_id: 38, sender_email: "current@example.test", sender_source }).detail, /Historical email unverified/);
  }
});

test("pending rows say planned and unknown pre-E5 senders retain unavailable identity", () => {
  assert.equal(senderIdentity({ account_id: 59, sender_email: "planned@example.test", sender_source: "planned_account" }).label, "Planned: planned@example.test");
  assert.equal(senderIdentity({ account_id: 0 }).label, "Sender unknown");
  assert.equal(senderIdentity({ account_id: 0 }, true).label, "Planned sender unavailable");
});

test("full sender address remains visible without truncation", () => {
  const address = "very-long-sender-account-address+tag@long-domain.example.test";
  assert.equal(senderIdentity({ account_id: 62, sender_email: address, sender_source: "send_snapshot" }).label, address);
});
