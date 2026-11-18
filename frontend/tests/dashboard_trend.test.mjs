import assert from "node:assert/strict";
import test from "node:test";
import { spawnSync } from "node:child_process";
import { buildResearchTrend } from "../src/lib/dashboardTrend.ts";

test("All time includes the full recorded history and missing calendar days", () => {
  const data = buildResearchTrend([
    { created_at: "2026-11-01", recommendation: "contact_now" },
    { created_at: "2026-11-03T14:20:00Z", recommendation: "nurture" },
    { created_at: "2026-11-03", recommendation: "contact_now" },
  ], 0, "2026-11-04");
  assert.deepEqual(data, [
    { day: "2026-11-01", total: 1, working: 1 },
    { day: "2026-11-02", total: 0, working: 0 },
    { day: "2026-11-03", total: 2, working: 1 },
    { day: "2026-11-04", total: 0, working: 0 },
  ]);
});

test("seven-day view ends today even when the latest research is older", () => {
  const data = buildResearchTrend([{ created_at: "2026-10-31", recommendation: "contact_now" }], 7, "2026-11-12");
  assert.equal(data.length, 7);
  assert.equal(data[0].day, "2026-11-06");
  assert.equal(data.at(-1).day, "2026-11-12");
  assert.ok(data.every(row => row.total === 0 && row.working === 0));
});

test("calendar arithmetic preserves leap days across a month boundary", () => {
  const data = buildResearchTrend([
    { created_at: "2024-02-28" },
    { created_at: "2024-02-29", recommendation: "contact_now" },
    { created_at: "2024-03-01" },
  ], 3, "2024-03-01");
  assert.deepEqual(data.map(row => row.day), ["2024-02-28", "2024-02-29", "2024-03-01"]);
  assert.deepEqual(data.map(row => row.total), [1, 1, 1]);
});

test("invalid and future dates cannot add invented trend activity", () => {
  assert.deepEqual(buildResearchTrend([
    { created_at: null },
    { created_at: "2026-02-30" },
    { created_at: "invalid" },
    { created_at: "2026-11-13" },
  ], 7, "2026-11-12"), []);
});

test("calendar keys preserve their research date in PKT and negative timezones", () => {
  const helper = new URL("../src/lib/dashboardTrend.ts", import.meta.url).href;
  for (const [timezone, expectedDay] of [["Asia/Karachi", "2026-11-12"], ["America/New_York", "2026-11-11"]]) {
    const code = `import { calendarDay, buildResearchTrend } from ${JSON.stringify(helper)};
      const today = calendarDay(new Date("2026-11-11T22:30:00Z"));
      process.stdout.write(JSON.stringify({ today, data: buildResearchTrend([{ created_at: today, recommendation: "contact_now" }], 1, today) }));`;
    const result = spawnSync(process.execPath, ["--input-type=module", "-e", code], { encoding: "utf8", env: { ...process.env, TZ: timezone } });
    assert.equal(result.status, 0, result.stderr);
    const output = JSON.parse(result.stdout);
    assert.equal(output.today, expectedDay);
    assert.deepEqual(output.data, [{ day: expectedDay, total: 1, working: 1 }]);
  }
});
