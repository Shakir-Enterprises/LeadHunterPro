import assert from "node:assert/strict";
import test from "node:test";
import { api, ApiError, googleAuthorizeUrl } from "../src/api/client.ts";

const stored = new Map([
  ["leadhunter.jwt", "legacy-private-jwt"], ["leadhunter.api_key", "private-api-key"],
  ["leadhunter.active_tenant", "tenant-7"],
]);
globalThis.localStorage = { getItem: (key) => stored.get(key) ?? null };
globalThis.location = { href: "https://leadhunter.example/reset-password", origin: "https://leadhunter.example", hostname: "leadhunter.example" };

function mockFetch(t, responder = () => new Response(JSON.stringify({ success: true }), { status: 200 })) {
  const calls = [];
  const original = globalThis.fetch;
  globalThis.fetch = async (url, init) => { calls.push({ url, init }); return responder(url, init); };
  t.after(() => { globalThis.fetch = original; });
  return calls;
}

test("public recovery submits only email or one-use token/password without stored auth or workspace secrets", async (t) => {
  const calls = mockFetch(t);
  await api.forgotPassword("member@example.com");
  await api.resetPassword("one-use-token", "new unique passphrase");
  assert.deepEqual(JSON.parse(calls[0].init.body), { email: "member@example.com" });
  assert.deepEqual(JSON.parse(calls[1].init.body), { token: "one-use-token", new_password: "new unique passphrase" });
  for (const { url, init } of calls) {
    assert.equal(init.method, "POST");
    assert.equal(init.credentials, "same-origin");
    assert.equal(init.cache, "no-store");
    assert.equal(init.referrerPolicy, "no-referrer");
    assert.equal(init.headers["X-LeadHunter-Request"], "1");
    for (const header of ["Authorization", "X-API-Key", "X-Tenant-ID", "X-LeadHunter-Session"]) {
      assert.equal(init.headers[header], undefined);
    }
    assert.ok(!url.includes("one-use-token"));
    assert.ok(!JSON.stringify(init).includes("legacy-private-jwt"));
    assert.ok(!JSON.stringify(init).includes("private-api-key"));
  }
});

test("browser login/signup request a cookie and canonical identity never forwards the stored JWT", async (t) => {
  const calls = mockFetch(t);
  await api.login("member", "existing password");
  await api.signup("member", "member@example.com", "unique passphrase");
  await api.getMe();
  for (const { init } of calls.slice(0, 2)) {
    assert.equal(init.headers["X-LeadHunter-Session"], "cookie");
    assert.equal(init.headers.Authorization, undefined);
  }
  assert.equal(calls[2].url, "/api/v1/auth/me");
  assert.equal(calls[2].init.method, "GET");
  assert.equal(calls[2].init.headers.Authorization, undefined);
  assert.equal(calls[2].init.credentials, "same-origin");
});

test("only the explicit migration exchange forwards its verified legacy bearer", async (t) => {
  const calls = mockFetch(t);
  await api.migrateSession("explicit-legacy-bearer");
  await api.logout();
  assert.equal(calls[0].init.headers.Authorization, "Bearer explicit-legacy-bearer");
  assert.equal(calls[0].init.headers["X-LeadHunter-Session"], "cookie");
  assert.equal(calls[0].init.headers["X-Tenant-ID"], undefined);
  assert.equal(calls[1].init.headers.Authorization, undefined);
});

test("server validation errors never echo submitted password inputs", async (t) => {
  mockFetch(t, () => new Response(JSON.stringify({ detail: [
    { loc: ["body", "new_password"], msg: "Invalid value", input: "DO-NOT-ECHO-THIS-PASSWORD" },
  ] }), { status: 422 }));
  await assert.rejects(api.resetPassword("token", "DO-NOT-ECHO-THIS-PASSWORD"), (error) => {
    assert.ok(error instanceof ApiError);
    assert.equal(error.status, 422);
    assert.equal(error.message, "Check the form fields and try again.");
    assert.ok(!error.message.includes("DO-NOT-ECHO"));
    return true;
  });
});

test("invalid credential details are neutral and rate limits expose Retry-After without account information", async (t) => {
  mockFetch(t, (url) => url.endsWith("/login")
    ? new Response(JSON.stringify({ detail: "That username exists but its password is wrong" }), { status: 401 })
    : new Response(JSON.stringify({ detail: "Too many requests" }), { status: 429, headers: { "Retry-After": "60" } }));
  await assert.rejects(api.login("member", "wrong"), (error) => error.message === "Username or password is incorrect.");
  await assert.rejects(api.forgotPassword("member@example.com"), (error) => error instanceof ApiError && error.status === 429 && error.retryAfter === 60);
});

test("OAuth browser navigation never puts the session secret in the URL", () => {
  const url = new URL(googleAuthorizeUrl(), location.origin);
  assert.equal(url.pathname, "/api/v1/email-accounts/google/authorize");
  assert.equal(url.searchParams.get("tenant_id"), "tenant-7");
  assert.equal(url.searchParams.get("token"), null);
  assert.ok(!url.href.includes("legacy-private-jwt"));
});
