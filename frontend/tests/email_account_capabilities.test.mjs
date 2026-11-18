import assert from "node:assert/strict";
import test from "node:test";
import { canSendCampaign, canSendFromAccount } from "../src/lib/emailAccountCapabilities.ts";

const google = (scopes, status = "connected") => ({ provider: "google", status, scopes });

test("connected read-only or identity-only Gmail is not a sending account", () => {
  for (const scopes of ["", "openid email profile", "gmail.readonly", "https://www.googleapis.com/auth/gmail.readonly"]) {
    assert.equal(canSendFromAccount(google(scopes)), false, scopes);
  }
});

test("Gmail send authorization accepts exact current and documented broader scopes", () => {
  for (const scope of ["gmail.send", "https://www.googleapis.com/auth/gmail.send",
    "gmail.compose", "https://www.googleapis.com/auth/gmail.compose",
    "gmail.modify", "https://www.googleapis.com/auth/gmail.modify", "https://mail.google.com/"]) {
    assert.equal(canSendFromAccount(google(`openid\n${scope}\temail`)), true, scope);
  }
  assert.equal(canSendFromAccount(google("https://www.googleapis.com/auth/gmail.send.extra")), false);
  assert.equal(canSendFromAccount(google("https://example.test/gmail.send")), false);
});

test("revoked or expired Gmail cannot send even with valid granted scopes", () => {
  assert.equal(canSendFromAccount(google("gmail.send", "revoked")), false);
  assert.equal(canSendFromAccount(google("https://mail.google.com/", "expired")), false);
  assert.equal(canSendFromAccount(undefined), false);
});

test("SMTP requires connected status and preserves its scope-free sending contract", () => {
  assert.equal(canSendFromAccount({ provider: "smtp", status: "connected", scopes: "" }), true);
  assert.equal(canSendFromAccount({ provider: "smtp", status: "revoked", scopes: "" }), false);
  assert.equal(canSendFromAccount({ provider: "unknown", status: "connected", scopes: "gmail.send" }), false);
});

test("existing campaigns retain usable fallback senders when the primary is revoked", () => {
  const accounts = [{ id: 1, ...google("gmail.send", "revoked") },
    { id: 2, provider: "smtp", status: "connected", scopes: "" }];
  assert.equal(canSendCampaign({ account_id: 1, account_ids: [1, 2] }, accounts), true);
  assert.equal(canSendCampaign({ account_id: 1, account_ids: [2] }, accounts), true);
  assert.equal(canSendCampaign({ account_id: 1, account_ids: [] }, accounts), false);
  assert.equal(canSendCampaign({ account_id: 2, account_ids: [] }, accounts), true);
});

test("unrelated senders and read-only campaign accounts do not permit existing send operations", () => {
  const accounts = [{ id: 1, ...google("gmail.readonly") }, { id: 9, ...google("gmail.send") }];
  assert.equal(canSendCampaign({ account_id: 1, account_ids: [1] }, accounts), false);
  assert.equal(canSendCampaign({ account_id: 99, account_ids: [1] }, accounts), false);
  assert.equal(canSendCampaign({ account_id: 9, account_ids: [9] }, accounts), true);
});
