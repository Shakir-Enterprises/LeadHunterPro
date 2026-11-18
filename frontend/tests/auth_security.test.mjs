import assert from "node:assert/strict";
import test from "node:test";
import { passwordPolicyError, readRecoveryLink } from "../src/lib/authSecurity.ts";
import { createAuthMutationQueue } from "../src/lib/authSession.ts";

test("password policy counts Unicode characters and enforces bcrypt's UTF-8 boundary", () => {
  assert.ok(passwordPolicyError("abcdefghijk"));
  assert.equal(passwordPolicyError("abcdefghijkl"), "");
  assert.ok(passwordPolicyError("😀".repeat(11)));
  assert.equal(passwordPolicyError("😀".repeat(12)), "");
  assert.equal(passwordPolicyError("é".repeat(36)), "");
  assert.ok(passwordPolicyError("é".repeat(37)));
  assert.equal(passwordPolicyError("a".repeat(72)), "");
  assert.ok(passwordPolicyError("a".repeat(73)));
  assert.equal(passwordPolicyError("😀".repeat(18)), "");
  assert.ok(passwordPolicyError("😀".repeat(19)));
});

const token = "aB9_-".repeat(8);
test("email recovery captures and removes a single token while preserving unrelated URL state", () => {
  assert.deepEqual(readRecoveryLink("?lang=en", `#token=${token}&step=reset`), {
    token, tokenPresent: true, invalid: false, cleanSearch: "?lang=en", cleanHash: "#step=reset",
  });
  assert.deepEqual(readRecoveryLink(`?token=${token}&lang=en`, "#step=reset"), {
    token, tokenPresent: true, invalid: false, cleanSearch: "?lang=en", cleanHash: "#step=reset",
  });
});

test("ambiguous, empty, malformed and oversized recovery tokens fail closed and leave no token in URL", () => {
  for (const [search, hash] of [
    [`?token=${token}&token=${token}`, ""], [`?token=${token}`, `#token=${token}`],
    ["?token=", ""], ["", "#token=short"], ["", "#token=contains%20a%20space"],
    ["", `#token=${"a".repeat(201)}`], ["?token=%3Cscript%3E", ""],
  ]) {
    const recovery = readRecoveryLink(search, hash);
    assert.equal(recovery.token, "");
    assert.equal(recovery.invalid, true);
    assert.equal(recovery.tokenPresent, true);
    assert.equal(recovery.cleanSearch, "");
    assert.equal(recovery.cleanHash, "");
  }
  assert.equal(readRecoveryLink("?lang=en", "").tokenPresent, false);
});

test("later logout cannot finish before an in-flight login sets its cookie", async () => {
  const queue = createAuthMutationQueue();
  const events = [];
  let finishLogin;
  const first = queue(async () => {
    events.push("login started");
    await new Promise((resolve) => { finishLogin = resolve; });
    events.push("login cookie set");
  });
  const second = queue(async () => { events.push("logout cookie cleared"); });
  await Promise.resolve();
  assert.deepEqual(events, ["login started"]);
  finishLogin();
  await Promise.all([first, second]);
  assert.deepEqual(events, ["login started", "login cookie set", "logout cookie cleared"]);
});

test("failed login does not prevent later password recovery or logout", async () => {
  const queue = createAuthMutationQueue();
  const rejected = queue(async () => { throw new Error("Invalid credentials"); });
  const next = queue(async () => "password reset completed");
  await assert.rejects(rejected, /Invalid credentials/);
  assert.equal(await next, "password reset completed");
});
