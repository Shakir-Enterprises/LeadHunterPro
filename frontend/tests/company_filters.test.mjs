import assert from "node:assert/strict";
import test from "node:test";
import { clearCompanyRefinements, isCompanyScoreValid } from "../src/lib/companyFilters.ts";

test("clear refinements recovers an empty result while preserving its collection and search", () => {
  const original = new URLSearchParams("folder=DryWall+Alaska&import_id=file-12&q=acme&campaign_status=unsent&recommendation=contact_now&bound=false&min_score=10&source=old-run&tag=priority&date=2026-11-12&crm_status=won");
  const cleared = clearCompanyRefinements(original);
  assert.equal(cleared.toString(), "folder=DryWall+Alaska&import_id=file-12&q=acme&campaign_status=unsent");
  assert.equal(original.get("crm_status"), "won");
});

test("clear refinements keeps an Inbox view in Inbox and resets a lone stage or source", () => {
  for (const query of ["crm_status=won", "source=old-run", "min_score=10", "bound=false"]) {
    assert.equal(clearCompanyRefinements(new URLSearchParams(query)).toString(), "");
  }
});

test("score requests allow empty, boundaries and fractional scores; reject invalid ranges", () => {
  for (const value of ["", "0", "10", "4.5", "0.25"]) assert.ok(isCompanyScoreValid(value), value);
  for (const value of ["-1", "11", "Infinity", "NaN", "abc", " "]) assert.ok(!isCompanyScoreValid(value), value);
});
