import assert from "node:assert/strict";
import test from "node:test";

import { replyRecipient } from "../src/lib/mailCompose.ts";

test("reply uses a company's Reply-To mailbox instead of its sending address", () => {
  assert.equal(replyRecipient({
    from: "Notifications <notifications@contractor.example>",
    "reply-to": "Quotes team <quotes@contractor.example>",
  }), "Quotes team <quotes@contractor.example>");
});

test("older messages without Reply-To still reply to the original sender", () => {
  assert.equal(replyRecipient({ from: "Jane <jane@contractor.example>" }), "Jane <jane@contractor.example>");
});

test("blank Reply-To does not create a reply without a recipient", () => {
  assert.equal(replyRecipient({ from: "jane@contractor.example", "reply-to": "   " }), "jane@contractor.example");
});
