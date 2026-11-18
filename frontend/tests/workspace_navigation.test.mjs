import assert from "node:assert/strict";
import test from "node:test";
import { workspaceAreas } from "../src/lib/workspaceNavigation.ts";

const routes = (...permissions) => workspaceAreas(...permissions).flatMap(area => area.items.map(item => item.to));

test("phone-only navigation exposes calling and excludes company/mail/admin commands", () => {
  assert.deepEqual(routes(false, true, false), ["/phones"]);
});
test("email-only navigation preserves research and outreach without phone/admin commands", () => {
  const available = routes(true, false, false);
  for (const route of ["/", "/research", "/leads", "/contacts", "/campaigns", "/email", "/settings"]) assert.ok(available.includes(route));
  assert.ok(!available.includes("/phones"));
  assert.ok(!available.includes("/admin"));
});
test("administrator navigation retains both workspaces and administration", () => {
  const available = routes(true, true, true);
  assert.ok(available.includes("/phones"));
  assert.ok(available.includes("/admin"));
  assert.equal(new Set(available).size, available.length);
});
